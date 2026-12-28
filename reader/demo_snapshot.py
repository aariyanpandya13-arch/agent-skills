"""Compatibility facade for the read-only DEMO snapshot coordinator.

Implementation is split into ``_snapshot_support`` to keep this public entry
point small. No transport, account access, or trading is performed here.
"""
from ._snapshot_support import (
    CURRENCIES, GBP, INTERVAL, MAX_NODES, MAX_ROWS, MAX_STRING,
    ORDER_OPTIONAL, ORDER_REQUIRED, ORIGINS, DemoSnapshotCollector, Progress,
    Snapshot, SnapshotError, snapshot_orders_are_well_formed,
)

__all__ = [
    "CURRENCIES", "GBP", "INTERVAL", "MAX_NODES", "MAX_ROWS", "MAX_STRING",
    "ORDER_OPTIONAL", "ORDER_REQUIRED", "ORIGINS", "DemoSnapshotCollector",
    "Progress", "Snapshot", "SnapshotError", "snapshot_orders_are_well_formed",
]
