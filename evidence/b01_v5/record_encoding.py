"""Fixed-width payment-record encoding and dense-block proof bounds.

This is a host encoding model, not a node database or header implementation.
"""

import hashlib
import unittest


KEY_SIZE = 163
BODY_SIZE = 240
LEAF_SIZE = 406
MAX_LEAVES = 256
MAX_LEAF_BYTES = 103_936


def _fixed(value, size, name):
    if not isinstance(value, bytes) or len(value) != size:
        raise ValueError(f"{name} must be {size} bytes")
    return value


def _uint(value, size, name):
    if not isinstance(value, int) or not 0 <= value < (1 << (8 * size)):
        raise ValueError(f"{name} does not fit {size} bytes")
    return value.to_bytes(size, "big")


def encode_leaf(leaf):
    """Encode the exact fixed-width schema stated in the design."""
    key = b"".join((
        _fixed(leaf["account"], 48, "account"),
        _fixed(leaf["event_id"], 32, "event_id"),
        _uint(leaf["kind"], 1, "kind"),
        _uint(leaf["leg_index"], 1, "leg_index"),
        _uint(leaf["direction"], 1, "direction"),
        _fixed(leaf["counterparty"], 48, "counterparty"),
        _fixed(leaf["holding_id"], 32, "holding_id"),
    ))
    results = leaf["resulting_holding_ids"]
    if len(results) > 4:
        raise ValueError("more than four resulting holdings")
    body = b"".join((
        _fixed(leaf["source_id"], 32, "source_id"),
        _fixed(leaf["body_holding_id"], 32, "body_holding_id"),
        _fixed(leaf["rule_hash"], 32, "rule_hash"),
        _uint(leaf["block_position"], 4, "block_position"),
        _uint(leaf["amount"], 3, "amount"),
        _uint(leaf["gross"], 3, "gross"),
        _uint(leaf["fee"], 3, "fee"),
        _uint(leaf["fee_source"], 1, "fee_source"),
        _uint(leaf["reason"], 1, "reason"),
        _uint(len(results), 1, "result_count"),
        *( _fixed(value, 32, "resulting_holding_id") for value in results),
    ))
    assert len(key) == KEY_SIZE
    assert len(body) <= BODY_SIZE
    body = body.ljust(BODY_SIZE, b"\0")
    encoded = b"\x01" + (KEY_SIZE + BODY_SIZE).to_bytes(2, "big") + key + body
    assert len(encoded) == LEAF_SIZE
    return encoded


def leaf_key(leaf):
    return (
        leaf["account"], leaf["event_id"], leaf["kind"], leaf["leg_index"],
        leaf["direction"], leaf["counterparty"], leaf["holding_id"],
    )


def leaf_hash(encoded):
    return hashlib.sha256(b"tau-payment-record-leaf-v1\0" + encoded).digest()


def node_hash(left, right):
    return hashlib.sha256(b"tau-payment-record-node-v1\0" + left + right).digest()


def dense_tree(leaves):
    if not 0 < len(leaves) <= MAX_LEAVES:
        raise ValueError("invalid block leaf count")
    keys = [leaf_key(leaf) for leaf in leaves]
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise ValueError("leaves are not sorted by unique full key")
    encoded = [encode_leaf(leaf) for leaf in leaves]
    levels = [[leaf_hash(value) for value in encoded]]
    while len(levels[-1]) > 1:
        row = levels[-1]
        if len(row) % 2:
            row = row + [row[-1]]
        levels.append([node_hash(row[i], row[i + 1]) for i in range(0, len(row), 2)])
    proofs = []
    for position in range(len(leaves)):
        path = []
        index = position
        for level in levels[:-1]:
            row = level if len(level) % 2 == 0 else level + [level[-1]]
            sibling = index ^ 1
            path.append((row[sibling], sibling > index))
            index //= 2
        proofs.append(path)
    return {
        "payload_bytes": sum(map(len, encoded)),
        "root": levels[-1][0],
        "proofs": proofs,
    }


def verify_dense_proof(leaf, path, root):
    value = leaf_hash(encode_leaf(leaf))
    for sibling, sibling_is_right in path:
        value = node_hash(value, sibling) if sibling_is_right else node_hash(sibling, value)
    return value == root


def sample_leaf(index=0, results=4):
    return {
        "account": (index // 256).to_bytes(1, "big").rjust(48, b"\0") if index < 256 else b"a" * 48,
        "event_id": index.to_bytes(4, "big").rjust(32, b"\0"),
        "kind": 1,
        "leg_index": index % 4,
        "direction": 1,
        "counterparty": b"c" * 48,
        "holding_id": b"h" * 32,
        "source_id": b"s" * 32,
        "body_holding_id": b"b" * 32,
        "rule_hash": b"r" * 32,
        "block_position": index,
        "amount": 0xFFFFFF,
        "gross": 0xFFFFFF,
        "fee": 0xFFFFFF,
        "fee_source": 1,
        "reason": 1,
        "resulting_holding_ids": [i.to_bytes(4, "big").rjust(32, b"\0") for i in range(results)],
    }


class RecordEncodingTests(unittest.TestCase):
    def test_largest_leaf_is_exactly_406_bytes(self):
        encoded = encode_leaf(sample_leaf())
        self.assertEqual(len(encoded), LEAF_SIZE)
        self.assertEqual(int.from_bytes(encoded[1:3], "big"), KEY_SIZE + BODY_SIZE)

    def test_leaf_schema_rejects_overflow_and_extra_holding(self):
        leaf = sample_leaf()
        leaf["amount"] = 1 << 24
        with self.assertRaises(ValueError):
            encode_leaf(leaf)
        leaf = sample_leaf(results=5)
        with self.assertRaises(ValueError):
            encode_leaf(leaf)
        leaf = sample_leaf()
        leaf["account"] = b"short"
        with self.assertRaises(ValueError):
            encode_leaf(leaf)

    def test_dense_block_matches_payload_and_proof_bounds(self):
        leaves = [sample_leaf(index) for index in range(MAX_LEAVES)]
        tree = dense_tree(leaves)
        self.assertEqual(tree["payload_bytes"], MAX_LEAF_BYTES)
        self.assertEqual(tree["payload_bytes"], 103_936)
        self.assertTrue(all(len(path) == 8 for path in tree["proofs"]))
        self.assertTrue(all(len(path) * 32 == 256 for path in tree["proofs"]))
        for index in (0, 1, 127, 128, 255):
            self.assertTrue(verify_dense_proof(leaves[index], tree["proofs"][index], tree["root"]))

    def test_dense_tree_rejects_duplicate_full_key(self):
        leaves = [sample_leaf(0), sample_leaf(0)]
        with self.assertRaises(ValueError):
            dense_tree(leaves)

    def test_dense_proof_detects_tampering(self):
        leaves = [sample_leaf(index) for index in range(16)]
        tree = dense_tree(leaves)
        leaf = sample_leaf(0)
        leaf["amount"] = 1
        self.assertFalse(verify_dense_proof(leaf, tree["proofs"][0], tree["root"]))

    def test_thirty_day_payload_and_header_arithmetic(self):
        blocks = 86_400
        self.assertEqual(MAX_LEAF_BYTES * blocks, 8_980_070_400)
        self.assertEqual(64 * blocks, 5_529_600)


if __name__ == "__main__":
    unittest.main(verbosity=2)
