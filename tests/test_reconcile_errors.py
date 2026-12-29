import unittest
from dataclasses import replace
from unittest.mock import patch
from test_reconcile import base, sample
from reconcile.snapshot import reconcile

class ReconciliationFailures(unittest.TestCase):
    def test_unhashable_status_is_latched(self):
        order, intent = sample()
        report = reconcile(base(active=[replace(order, status=[])], intents=[intent]))
        self.assertTrue(report.unresolved_latched)
        self.assertFalse(report.trade_permission)
        self.assertFalse(report.broker_verified)

    def test_unexpected_internal_error_is_latched(self):
        with patch("reconcile.snapshot._reconcile", side_effect=ValueError("unsafe input")):
            report = reconcile(base())
        self.assertTrue(report.unresolved_latched)
        self.assertIn("invalid_or_unsafe_input", [x.code for x in report.discrepancies])
        self.assertFalse(report.trade_permission)
