"""End-to-end synthetic shadow evaluation. Offline only; never grants order authority."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal, localcontext
import json
from typing import Optional, Tuple

from budget import guard
from reconcile import snapshot as reconcile_snapshot
from reconcile.types import ReconcileInput, Report


@dataclass(frozen=True)
class ShadowInput:
    """Typed synthetic records only; explicitly not a broker/API DTO."""
    account: guard.Account
    plan: guard.Plan
    reconciliation: ReconcileInput
    now_utc: datetime
    trusted_utc: datetime


@dataclass(frozen=True)
class ShadowResult:
    input_passed: bool
    input_reasons: Tuple[str, ...]
    reconciliation_passed: bool
    reconciliation_reasons: Tuple[str, ...]
    budget_passed: bool
    budget_reasons: Tuple[str, ...]
    hypothetical_passed: bool
    reconciliation_report: Optional[Report]
    budget_result: Optional[guard.Result]
    broker_verified: bool = False
    order_authorized: bool = False

    def as_dict(self) -> dict:
        """Stable, JSON-safe output; positive means hypothetical checks only."""
        br = self.budget_result
        return {
            "label": "OFFLINE SYNTHETIC SHADOW ONLY",
            "input": {"passed": self.input_passed, "reasons": list(self.input_reasons)},
            "reconciliation": {
                "passed": self.reconciliation_passed,
                "reasons": list(self.reconciliation_reasons),
                "discrepancies": ([d.code for d in self.reconciliation_report.discrepancies]
                                  if self.reconciliation_report is not None else None),
            },
            "budget": {
                "passed": self.budget_passed,
                "reasons": list(self.budget_reasons),
                "proposed_notional_gbp": str(br.proposed_notional_gbp) if br and br.proposed_notional_gbp is not None else None,
                "budget_used_gbp": str(br.budget_used_gbp) if br and br.budget_used_gbp is not None else None,
                "planned_stop_risk_gbp": str(br.planned_stop_risk_gbp) if br and br.planned_stop_risk_gbp is not None else None,
            },
            "hypothetical_passed": self.hypothetical_passed,
            "broker_verified": False,
            "order_authorized": False,
            "boundary": "No broker/network/credentials/execution. Synthetic consistency is not proof, completeness, authenticated witness, event origin, or order protection. Stops may gap.",
        }


def _safe_result(input_passed=False, input_reasons=("invalid_or_unsupported_input",),
                 rec_passed=False, rec_reasons=("not_evaluated",), budget_passed=False,
                 budget_reasons=("not_evaluated",), report=None, budget_result=None):
    passed = bool(input_passed and rec_passed and budget_passed)
    return ShadowResult(input_passed, tuple(input_reasons), rec_passed, tuple(rec_reasons),
                        budget_passed, tuple(budget_reasons), passed, report, budget_result,
                        False, False)


from .checks import _semantic_adapter_check



def run_shadow(data: ShadowInput) -> ShadowResult:
    """Run reconcile then account-wide budget assessment; errors deny, never escape."""
    if type(data) is not ShadowInput:
        return _safe_result()
    if type(data.account) is not guard.Account or type(data.plan) is not guard.Plan or type(data.reconciliation) is not ReconcileInput:
        return _safe_result(input_reasons=("typed_synthetic_records_required",))

    try:
        input_reasons = _semantic_adapter_check(data.account, data.reconciliation)
    except Exception:
        input_reasons = ("typed_adapter_exception_fail_closed",)
    input_passed = not input_reasons

    report = None
    rec_reasons = []
    try:
        # The baseline reconciler adds/subtracts Decimal quantities; isolate it
        # from ambient precision just as the budget guard isolates its arithmetic.
        with localcontext() as ctx:
            ctx.prec = 120
            ctx.Emax = 999999999
            ctx.Emin = -999999999
            report = reconcile_snapshot.reconcile(data.reconciliation)
        if type(report) is not Report:
            rec_reasons.append("unexpected_reconciliation_result_type")
        else:
            if report.broker_verified is not False:
                rec_reasons.append("unsafe_reconciliation_verification_claim")
            if report.trade_permission is not False:
                rec_reasons.append("unsafe_reconciliation_permission_claim")
            if report.label != "SYNTHETIC/UNVERIFIED":
                rec_reasons.append("unexpected_reconciliation_label")
            if type(report.discrepancies) is not tuple:
                rec_reasons.append("invalid_reconciliation_discrepancies")
            else:
                rec_reasons.extend("reconcile:" + d.code for d in report.discrepancies if hasattr(d, "code"))
                if any(not hasattr(d, "code") for d in report.discrepancies):
                    rec_reasons.append("invalid_reconciliation_discrepancy")
            if report.unresolved_latched is not False:
                rec_reasons.append("reconciliation_unresolved_or_latched")
    except Exception:
        rec_reasons.append("reconciliation_exception_fail_closed")
    rec_reasons.extend(input_reasons)
    rec_passed = not rec_reasons

    budget_result = None
    budget_reasons = []
    try:
        # The guard's consistency flag is never trusted from input. It becomes true
        # only when both typed-view agreement and synthetic reconciliation pass.
        safe_account = replace(data.account, state_consistent=bool(input_passed and rec_passed))
        budget_result = guard.assess(safe_account, data.plan,
                                     now_utc=data.now_utc, trusted_utc=data.trusted_utc)
        if type(budget_result) is not guard.Result:
            budget_reasons.append("unexpected_budget_result_type")
        else:
            if budget_result.broker_verified is not False:
                budget_reasons.append("unsafe_budget_verification_claim")
            if budget_result.order_authorized is not False:
                budget_reasons.append("unsafe_budget_permission_claim")
            reasons = budget_result.reasons
            allowed = budget_result.allowed_for_hypothetical_analysis
            if type(reasons) is not tuple:
                budget_reasons.append("invalid_budget_result_reasons")
            elif allowed is not True:
                if reasons:
                    budget_reasons.extend("budget:" + str(code) for code in reasons)
                else:
                    budget_reasons.append("budget_assessment_denied_without_reason")
            elif reasons:
                budget_reasons.append("inconsistent_budget_result_reasons")
    except Exception:
        budget_reasons.append("budget_exception_fail_closed")
    budget_passed = not budget_reasons and type(budget_result) is guard.Result
    return _safe_result(input_passed, input_reasons or (), rec_passed,
                        tuple(dict.fromkeys(rec_reasons)) or (), budget_passed,
                        tuple(dict.fromkeys(budget_reasons)) or (), report, budget_result)


def example_input(now: Optional[datetime] = None) -> ShadowInput:
    """A clearly synthetic all-empty account fixture for local demonstration."""
    captured = now or datetime.now(timezone.utc)
    return ShadowInput(
        account=guard.Account(
            scope="DEMO-SYNTHETIC", account_scope_confirmed=True, complete=True,
            captured_at=captured, clock_trusted=True, equity_gbp=Decimal("1000"),
            equity_scope_confirmed=True, fx_conversion_confirmed=True,
            holdings_complete=True, holdings=(), orders_complete=True, orders=(),
            state_consistent=False,  # forcibly derived by run_shadow, not trusted
        ),
        plan=guard.Plan("SYNTH", Decimal("100"), Decimal("95"), Decimal("1"), captured),
        reconciliation=ReconcileInput(
            environment="DEMO", account_scope="DEMO-SYNTHETIC", evaluated_at=captured,
            max_age=timedelta(seconds=30),
            positions=reconcile_snapshot.PositionSnapshot(captured, True, ()),
            active_orders=reconcile_snapshot.OrderSnapshot(captured, True, ()),
            history=reconcile_snapshot.HistorySnapshot(captured, (), 1, True),
            intents=reconcile_snapshot.IntentSnapshot(captured, True, ()),
        ),
        now_utc=captured, trusted_utc=captured,
    )


if __name__ == "__main__":
    print(json.dumps(run_shadow(example_input()).as_dict(), indent=2))
