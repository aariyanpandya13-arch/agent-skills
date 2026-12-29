"""Offline, read-only synthetic Trading 212 paging boundary."""

from .reader import (
    ACTIVE_ORDERS,
    CURRENT_POSITIONS,
    HISTORICAL_ORDERS,
    IncompleteRead,
    ReadResult,
    SyntheticReader,
)

__all__ = [
    "ACTIVE_ORDERS", "CURRENT_POSITIONS", "HISTORICAL_ORDERS",
    "IncompleteRead", "ReadResult", "SyntheticReader",
]
