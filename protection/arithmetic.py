"""Bounded Decimal primitives for the offline protection model."""
from contextlib import contextmanager
from decimal import Decimal, localcontext

MAX_VALUE = Decimal("1e12")
MIN_VALUE = Decimal("1e-12")


@contextmanager
def bounded_context():
    """Use fixed precision/range while preserving caller-requested traps."""
    with localcontext() as ctx:
        ctx.prec = 120
        ctx.Emax = 999999999
        ctx.Emin = -999999999
        yield ctx


def supported_positive_decimal(value):
    """Exact Decimal, bounded scale and magnitude; reject lookalike inputs."""
    if type(value) is not Decimal or not value.is_finite() or value <= 0:
        return False
    magnitude = value.copy_abs()
    return (len(value.as_tuple().digits) <= 28
            and MIN_VALUE <= magnitude <= MAX_VALUE)
