# Independent research/simulation review

## Outcome

No definite hidden functional-correctness bug was established in the reviewed published snapshot, so no strategy or simulator code was changed. This review is about software behavior only; synthetic performance is not evidence of a real trading edge.

Reviewed source: `/tmp/agent-skills-audit-snapshot` (the available snapshot). Relevant files: `research/simulation.py`, `research/validation.py`, `research/prototype.py`, `research/models.py`, and `tests/test_research_{simulation,validation,results}.py` plus the research ledger tests.

## Adversarial check: gap risk exceeds planned risk

Reproducible with the snapshot test fixture (`PYTHONPATH=/tmp/agent-skills-audit-snapshot`): create 20 synthetic bars, keep only `ALPHA`, set bar 5 to `open=100, high=101, low=99, close=100`, and bar 6 to `open=1, high=2, low=0.5, close=1.5`; call:

```python
_simulate({'ALPHA': bars}, Candidate(2, 0.10), 5, 6, 500.0, 0.005, 0.20)
```

Observed: entry at £100; stop-gap exit at the next open, £1; final equity £475.25 (−4.95%); `max_planned_risk_fraction` remains 0.5%. The planned stop risk is £2.50, while this adverse gap loses £24.75. The simulator correctly fills a gap stop at the open rather than the stop price. This is a high-impact limitation, not a newly discovered code defect: the prototype already warns that stop fills are idealized and gap/slippage are not modelled realistically (the simulator uses the bar open for a gap exit), and `max_planned_risk_fraction` is explicitly planned risk rather than a guaranteed loss cap. Do not present the position-sizing figure as a hard loss limit.

## Other correctness checks

- Existing tests exercise next-open entry / prior-close signal timing, touch and gap stops, final mark-to-market, stop re-entry delay, and holdout non-leakage.
- Input validation requires strictly increasing canonical dates, aligned series, valid positive finite OHLC, consistent bars, and rejects stale gaps.
- Training selection ends before holdout; benchmark uses holdout-start open through final close. Existing regression tests check these behaviors.
- The implementation does not deduct fees, spread, FX, taxes, or other costs. This is documented in the caveats, but it means reported returns are gross idealized simulation results and may not survive realistic costs.

## Verification

Command: `PYTHONPATH=/tmp/agent-skills-audit-snapshot python -m unittest discover -s /tmp/agent-skills-audit-snapshot/tests -p 'test_research_*.py' -v`

Result: 14 tests passed. A separate one-symbol adversarial gap-stop run passed the assertions above and reproduced the stated £24.75 loss. No broker/network/order path was invoked; no local baseline or published source was modified.
