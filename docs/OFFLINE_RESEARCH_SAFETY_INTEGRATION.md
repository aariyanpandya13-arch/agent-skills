# Synthetic offline research/safety integration

`integration.offline_research_safety.run_synthetic_research_review` joins the existing corporate-action-aware, costed replay to the existing review-only preflight evidence assessment and local sticky operator stop. It accepts caller-supplied bars/signals/actions only when the provenance mapping explicitly asserts `synthetic_only: true`. This is not independently verified.

The assessment intentionally supplies **no** preflight evidence. Its gates therefore remain `missing`; the position-protection/risk status is `missing_unverified`, unverified, and blocks any action. Even a clear local latch only allows the offline replay to run. A missing, active, unreadable, or unsupported/injected latch blocks the replay. Only an exact `OperatorLatch` is accepted; the adapter rebuilds a clean instance and checks its local stop marker. The latch's lock helper may create its private directory and lock file before reading the marker, so this call has local filesystem side effects; run it only with an appropriate private local state directory. This is not a read-only file operation. The local latch is a veto for cooperating local processes, not broker control.

The simulator validates bar chronology/gaps and action records, then reports history dates, synthetic trades, cost assumptions, corporate-action count, equity and explicit caveats. It preserves caller provenance as an assertion and reports unknowns rather than upgrading data or risk claims to verified facts.

**Never actionable:** this integration has no network, broker/account, order, credential, or execution path. Simulation trade records are hypothetical fills only; output always states `actionable: false`, `orders_allowed: false`, and `trading_enabled: false`. Passing tests verifies software behavior against synthetic fixtures only; it is not trading readiness, strategy validation, source validation, or evidence of profitability.

Run the focused offline tests with:

```sh
python -m unittest tests.test_offline_research_safety
```
