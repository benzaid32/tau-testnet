# What the payment rule tests cover

`tests/test_payment_rules.py` checks the rule manager. `tests/test_payment_rule_engine.py` checks what block apply does with the rule outputs. These two files have 31 tests. Run them with:

```sh
python -m pytest tests/test_payment_rules.py tests/test_payment_rule_engine.py -q
```

In `test_composition_split_allowance_refund`, a Python evaluator supplies the outputs. The test checks that a credit of 5,000 sends 1,000 to savings and holds 4,000. Three draws release 1,200 in total. The deadline block returns 2,800. The test checks the balances and fees after apply. It doesn't run the combined clause on Tau.

`tests/test_payment_rule_proof_native.py` runs six individual clauses on Tau: a split, a split with a royalty, a hold, a refund, an allowance and a next due time. [CI at 8f12191](https://github.com/benzaid32/tau-testnet/actions/runs/46152696847) ran all six. Running this file without the native module skips it.

The remaining check is to install one clause through the wallet, send the credit through the node and see the same split, draws and refund on two nodes. Check an early draw and a second draw in the same week. Restart one node before the refund and compare the final balances and receipts after replay. The unsplit grant is a separate case: 5,000 held minus 1,200 drawn leaves 3,800 to refund.
