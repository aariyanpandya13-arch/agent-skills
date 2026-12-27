# Offline end-to-end fixture check

`tests/test_offline_end_to_end.py` runs the existing synthetic demo snapshot
collector, `review_offline_safety`, and costed synthetic research/safety adapter
together. Its endpoint payloads and dated bars are fabricated; snapshot evidence
and provenance remain caller assertions, and missing preflight stays blocked. The account review and research report remain separate sections under a test-only scenario label; there is no verified account-to-history identity or shared as-of join. `history_status` means simulator structure checks ran, not that source, completeness, currency, or look-ahead were validated.

The test uses only a local fixture transport and a temporary operator-latch
directory. Its only `orders` endpoint method is read-only. Research cash is an
explicit simulation input, not verified account balance or permission. The
reports must remain non-actionable: no order creation, execution, authorization,
network, credentials, or live account access is part of this test.

Run with:

```sh
python -m unittest tests.test_offline_end_to_end -v
```
