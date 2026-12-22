import unittest
from decimal import InvalidOperation
from unittest.mock import patch

from risk.engine import assess


class ArithmeticFailClosedTests(unittest.TestCase):
    def test_manual_reset_flag_rejects_integer_bool_lookalikes(self):
        from test_risk_engine import good_account, good_intent, NOW
        for value in (0, 1):
            result = assess(good_intent(), good_account(manual_reset_approved=value), now_utc=NOW, trusted_utc=NOW)
            self.assertFalse(result.approved)
            self.assertIn("invalid_manual_reset_flag", result.reasons)

    def test_decimal_arithmetic_error_returns_deny(self):
        with patch("risk.engine._assess", side_effect=InvalidOperation):
            result = assess(None, None, now_utc=None, trusted_utc=None)
        self.assertFalse(result.approved)
        self.assertIsNone(result.quantity)
        self.assertIn("arithmetic_error_fail_closed", result.reasons)


if __name__ == "__main__":
    unittest.main()
