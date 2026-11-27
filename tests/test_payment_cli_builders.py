"""CLI builders for the five payment wire types.

The builders are the wallet's only way to make these transactions, so their
normalisation is part of the wire contract: the config the CLI signs must be
the config the node parses, and the owner checks must fail before signing.

Skipped when libp2p is absent: `tau_testnet_cli.tx` imports the node's signing
module, which imports the network package.
"""
import pytest

pytest.importorskip("libp2p")

from tau_testnet_cli import tx as tx_mod  # noqa: E402

OWNER = "aa" * 48
BOB = "bb" * 48
CLAUSE = "always ( ( o31[t]:bv[24] = { #x000000 }:bv[24] ) )."
HARD_END = 1796000000
EXPIRE = 1795737000


def _config(**over):
    raw = {
        "owner": OWNER,
        "parties": [OWNER, BOB, "", "", "", "", "", ""],
        "open_slots": 0,
        "triggers": 2,
        "period_kind": "week",
        "period_seconds": 0,
        "first_due_at": 0,
        "hard_end": HARD_END,
        "refund_slot": 1,
        "max_per_run": 100,
        "max_total": 1000,
        "max_occurrences": 5,
        "max_fee_per_run": 50,
    }
    raw.update(over)
    return raw


def _install(**over):
    return tx_mod.build_payment_install_tx(
        sender_pubkey=OWNER,
        sequence_number=0,
        expiration_time=EXPIRE,
        expire_at_height=50,
        config=_config(**over),
        rule_text=CLAUSE,
    )


def test_install_and_update_carry_the_parsed_config():
    tx = _install()
    assert tx["tx_type"] == "payment_install"
    assert tx["config"]["owner"] == OWNER
    assert tx["config"]["parties"] == [OWNER, BOB, "", "", "", "", "", ""]
    assert tx["config"]["period_seconds"] == 0
    assert tx["config"]["o5_exempt"] == 0

    update = tx_mod.build_payment_update_tx(
        sender_pubkey=OWNER,
        sequence_number=1,
        expiration_time=EXPIRE,
        expire_at_height=50,
        config=_config(max_total=2000),
        rule_text=CLAUSE,
    )
    assert update["tx_type"] == "payment_update"
    assert update["config"]["max_total"] == 2000


def test_install_rejects_a_foreign_owner_and_unknown_fields():
    with pytest.raises(ValueError):
        tx_mod.build_payment_install_tx(
            sender_pubkey=BOB,
            sequence_number=0,
            expiration_time=EXPIRE,
            expire_at_height=50,
            config=_config(),
            rule_text=CLAUSE,
        )
    with pytest.raises(ValueError):
        _install(bad_field=1)
    with pytest.raises(ValueError):
        _install(parties=[OWNER])


def test_execute_carries_open_keys_and_data():
    tx = tx_mod.build_payment_execute_tx(
        sender_pubkey=BOB,
        sequence_number=0,
        expiration_time=EXPIRE,
        expire_at_height=50,
        owner=OWNER,
        version=3,
        amount=10,
        open_keys={2: BOB},
        executor_data=[1, 2],
    )
    assert tx["tx_type"] == "payment_execute"
    assert tx["open_keys"] == {"2": BOB}
    assert tx["executor_data"] == [1, 2]
    assert tx["version"] == 3 and tx["amount"] == 10


def test_remove_is_owner_only_and_close_is_not():
    remove = tx_mod.build_payment_remove_tx(
        sender_pubkey=OWNER,
        sequence_number=0,
        expiration_time=EXPIRE,
        expire_at_height=50,
        owner=OWNER,
    )
    assert remove["tx_type"] == "payment_remove"

    with pytest.raises(ValueError):
        tx_mod.build_payment_remove_tx(
            sender_pubkey=BOB,
            sequence_number=0,
            expiration_time=EXPIRE,
            expire_at_height=50,
            owner=OWNER,
        )

    close = tx_mod.build_payment_close_tx(
        sender_pubkey=BOB,
        sequence_number=0,
        expiration_time=EXPIRE,
        expire_at_height=50,
        owner=OWNER,
    )
    assert close["tx_type"] == "payment_close"
    assert close["owner"] == OWNER
