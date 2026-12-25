"""Focused checks for the generic, offline demo planning input validator."""
import unittest
from decimal import Decimal

from demo_planning import (
    DemoPlanConfig,
    PlanningClassification,
    PlanningInputError,
)


class DemoPlanningTests(unittest.TestCase):
    def test_user_estimates_are_informational_and_can_match(self):
        result = DemoPlanConfig("1000.00", Decimal("300.00"), 700).summarize()
        self.assertEqual(result.classification, PlanningClassification.KNOWN_COMPONENTS_MATCH_ESTIMATE)
        self.assertEqual(result.known_components_total, Decimal("1000.00"))
        self.assertEqual(result.unexplained_target_difference, Decimal("0.00"))
        self.assertEqual(result.provenance, "user_provided_unverified")
        self.assertTrue(result.informational_only)
        self.assertFalse(hasattr(result, "trade_approved"))

    def test_unknown_investments_keep_total_and_difference_unavailable(self):
        result = DemoPlanConfig(1000, 300, None).summarize()
        self.assertEqual(result.classification, PlanningClassification.INVESTMENT_VALUE_UNKNOWN)
        self.assertIsNone(result.known_investment_value)
        self.assertIsNone(result.known_components_total)
        self.assertIsNone(result.unexplained_target_difference)
        self.assertEqual(result.positions_status, "unknown_not_supplied")
        self.assertEqual(result.open_orders_status, "unknown_not_supplied")

    def test_below_estimate_difference_does_not_claim_empty_positions(self):
        result = DemoPlanConfig(1000, 250, 600).summarize()
        self.assertEqual(result.classification, PlanningClassification.KNOWN_COMPONENTS_BELOW_ESTIMATE)
        self.assertEqual(result.known_components_total, Decimal("850"))
        self.assertEqual(result.unexplained_target_difference, Decimal("150"))
        self.assertEqual(result.positions_status, "unknown_not_supplied")
        self.assertEqual(result.open_orders_status, "unknown_not_supplied")

    def test_cash_and_investments_over_target_are_rejected_with_clarification(self):
        for args in ((100, 101, None), (100, 60, 41)):
            with self.subTest(args=args), self.assertRaisesRegex(PlanningInputError, "initial planning estimate"):
                DemoPlanConfig(*args)

    def test_amounts_must_be_finite_nonnegative_and_exact_inputs(self):
        invalid_values = (True, False, 1.0, -1, Decimal("-0"), "NaN", "Infinity", "not money")
        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(PlanningInputError):
                DemoPlanConfig(value, 0, None)

    def test_amount_precision_and_scale_are_bounded(self):
        for value in ("123456789012345", "1.12345", "1234567890123456789"):
            with self.subTest(value=value), self.assertRaises(PlanningInputError):
                DemoPlanConfig(value, 0, None)
        # Supported bounds include ordinary fractional currency amounts.
        result = DemoPlanConfig("1000.0000", "0.0001", "999.9999").summarize()
        self.assertEqual(result.classification, PlanningClassification.KNOWN_COMPONENTS_MATCH_ESTIMATE)

    def test_no_double_count_and_unknown_components_stay_unknown(self):
        # Target is a reference estimate, not added to cash or investment values.
        result = DemoPlanConfig(1000, 320, 480).summarize()
        self.assertEqual(result.known_components_total, Decimal("800"))
        self.assertEqual(result.unexplained_target_difference, Decimal("200"))
        unknown = DemoPlanConfig(1000, 320).summarize()
        self.assertIsNone(unknown.known_components_total)
        self.assertIsNone(unknown.unexplained_target_difference)


    def test_decimal_calculations_ignore_host_precision(self):
        from decimal import localcontext

        with localcontext() as context:
            context.prec = 2
            result = DemoPlanConfig("1000.00", "123.45", "876.55").summarize()
        self.assertEqual(result.known_components_total, Decimal("1000.00"))
        self.assertEqual(result.unexplained_target_difference, Decimal("0.00"))


if __name__ == "__main__":
    unittest.main()
