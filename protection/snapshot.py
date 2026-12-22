"""Pure snapshot construction for the offline protection model."""
from .events import ExposureStatus, Snapshot


def build_snapshot(sequence, position, covered, realized_pnl, realized_loss,
                   planned_risk, requests):
    unresolved = any(
        req.duplicate_possible or req.status in ("submitted", "delayed", "ambiguous")
        for req in requests.values()
    )
    if unresolved:
        status = ExposureStatus.UNCERTAIN
    elif position == 0:
        status = ExposureStatus.FLAT
    elif covered >= position:
        status = ExposureStatus.COVERAGE_MATCHED
    else:
        status = ExposureStatus.UNPROTECTED
    return Snapshot(
        sequence=sequence,
        position_quantity=position,
        stop_covered_quantity=covered,
        exposure_status=status,
        realized_pnl=realized_pnl,
        realized_loss=realized_loss,
        planned_risk=planned_risk,
        realized_loss_exceeds_planned_risk=realized_loss > planned_risk,
        authorized=False,
    )
