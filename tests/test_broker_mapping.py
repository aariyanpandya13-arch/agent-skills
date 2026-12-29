import copy
import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker_mapping import MappingContext, MappingError, map_account_summary, map_open_positions
from broker_mapping.fixtures import SYNTHETIC_ACCOUNT_SUMMARY, SYNTHETIC_OPEN_POSITIONS

CTX = MappingContext("demo", 987654321, True)


class MappingTests(unittest.TestCase):
    def summary(self):
        return copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)

    def positions(self):
        return copy.deepcopy(SYNTHETIC_OPEN_POSITIONS)

    def test_synthetic_fixtures_map_exactly_and_never_authorize(self):
        a = map_account_summary(self.summary(), CTX)
        snapshot = map_open_positions(self.positions(), CTX, a.currency)
        self.assertFalse(snapshot.verified)
        self.assertFalse(snapshot.authorized)
        p, = snapshot.positions
        self.assertEqual(a.cash_available_to_trade, D("500.00"))
        self.assertEqual(a.investments_realized_profit_loss, D("-1.25"))
        self.assertEqual(p.quantity, D("1.25"))
        self.assertEqual(p.instrument_currency, "USD")
        self.assertEqual(p.wallet_currency, "GBP")
        self.assertIsNone(p.wallet_fx_impact)
        self.assertEqual(p.created_at_raw, "2025-01-02T03:04:05Z")
        for value in (a, p):
            self.assertIs(value.verified, False)
            self.assertIs(value.authorized, False)

    def test_account_id_and_caller_asserted_demo_scope_are_required(self):
        for bad in (MappingContext("live", 987654321, True),
                    MappingContext("demo", 987654321, False),
                    MappingContext("demo", True, True),
                    MappingContext("demo", 0, True)):
            with self.subTest(context=bad), self.assertRaises(MappingError):
                map_account_summary(self.summary(), bad)
        raw = self.summary()
        raw["id"] += 1
        with self.assertRaises(MappingError):
            map_account_summary(raw, CTX)
        raw = self.summary()
        raw["id"] = True
        with self.assertRaises(MappingError):
            map_account_summary(raw, CTX)

    def test_exact_shape_missing_null_and_unknown_fields_fail(self):
        for mutate in (
            lambda x: x.pop("currency"),
            lambda x: x.update(currency=None),
            lambda x: x.update(unreviewed=1),
            lambda x: x["cash"].update(unreviewed=1),
            lambda x: x["investments"].pop("totalCost"),
        ):
            raw = self.summary()
            mutate(raw)
            with self.subTest(raw=raw), self.assertRaises(MappingError):
                map_account_summary(raw, CTX)

    def test_unknown_currency_fails_closed(self):
        for code in (None, "XYZ", "gbp", "GBP "):
            raw = self.summary()
            raw["currency"] = code
            with self.subTest(code=code), self.assertRaises(MappingError):
                map_account_summary(raw, CTX)

    def test_bool_float_nonfinite_and_string_numbers_rejected(self):
        for bad in (True, 1.5, float("nan"), D("NaN"), D("Infinity"), "1.25"):
            raw = self.summary()
            raw["cash"]["availableToTrade"] = bad
            with self.subTest(value=bad), self.assertRaises(MappingError):
                map_account_summary(raw, CTX)
        for bad in (D("1.000000000000000001e18"), D("1e-19"), D("1e19"), D("1." + "1" * 38)):
            raw = self.summary()
            raw["cash"]["availableToTrade"] = bad
            with self.subTest(bounded=bad), self.assertRaises(MappingError):
                map_account_summary(raw, CTX)
        raw = self.summary()
        raw["investments"]["totalCost"] = D("-0.01")
        with self.assertRaises(MappingError):
            map_account_summary(raw, CTX)

    def test_negative_profit_loss_is_preserved_not_clamped(self):
        summary = map_account_summary(self.summary(), CTX)
        self.assertEqual(summary.investments_realized_profit_loss, D("-1.25"))
        row = self.positions()[0]
        row["walletImpact"]["unrealizedProfitLoss"] = D("-5")
        pos, = map_open_positions([row], CTX, "GBP").positions
        self.assertEqual(pos.wallet_unrealized_profit_loss, D("-5"))
        row["walletImpact"]["fxImpact"] = D("-0.25")
        pos, = map_open_positions([row], CTX, "GBP").positions
        self.assertEqual(pos.wallet_fx_impact, D("-0.25"))

    def test_open_positions_reject_malformed_duplicate_and_empty_rows(self):
        row = self.positions()[0]
        for field, value in (("quantity", D("0")), ("quantity", D("-1")),
                             ("currentPrice", 2.0), ("createdAt", None)):
            bad = copy.deepcopy(row)
            bad[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(MappingError):
                map_open_positions([bad], CTX, "GBP")
        for field, value in (("ticker", "AAPL"), ("ticker", "aapl_US_EQ"),
                             ("isin", "not-an-isin"), ("currency", "XYZ")):
            bad = copy.deepcopy(row)
            target = bad["instrument"] if field in ("ticker", "isin", "currency") else bad
            target[field] = value
            with self.subTest(field=field), self.assertRaises(MappingError):
                map_open_positions([bad], CTX, "GBP")
        with self.assertRaises(MappingError):
            map_open_positions([row, copy.deepcopy(row)], CTX, "GBP")
        alias = copy.deepcopy(row)
        alias["instrument"]["ticker"] = "AAPL_US_STK"
        with self.assertRaises(MappingError):
            map_open_positions([row, alias], CTX, "GBP")
        for bad_time in ("not-a-date", "2025-02-30T03:04:05Z", "2025-01-02"):
            invalid = copy.deepcopy(row)
            invalid["createdAt"] = bad_time
            with self.subTest(createdAt=bad_time), self.assertRaises(MappingError):
                map_open_positions([invalid], CTX, "GBP")
        with self.assertRaises(MappingError):
            map_open_positions({}, CTX, "GBP")
        empty = map_open_positions([], CTX, "GBP")
        self.assertEqual(empty.positions, ())
        self.assertFalse(empty.verified)
        self.assertFalse(empty.authorized)
        bad = copy.deepcopy(row)
        bad["extra"] = 1
        with self.assertRaises(MappingError):
            map_open_positions([bad], CTX, "GBP")

    def test_component_quantity_cannot_exceed_position(self):
        for field in ("quantityAvailableForTrading", "quantityInPies"):
            row = self.positions()[0]
            row[field] = row["quantity"] + 1
            with self.subTest(field=field), self.assertRaises(MappingError):
                map_open_positions([row], CTX, "GBP")

    def test_position_currency_and_zero_availability_semantics(self):
        row = self.positions()[0]
        row["quantityAvailableForTrading"] = D("0")
        row["quantityInPies"] = 0
        pos, = map_open_positions([row], CTX, "GBP").positions
        self.assertEqual(pos.quantity_available_for_trading, D("0"))
        row["walletImpact"]["currency"] = "USD"
        with self.assertRaises(MappingError):
            map_open_positions([row], CTX, "GBP")
        with self.assertRaises(MappingError):
            map_open_positions(self.positions(), CTX, "XYZ")
        row = self.positions()[0]
        row["walletImpact"]["fxImpact"] = float("inf")
        with self.assertRaises(MappingError):
            map_open_positions([row], CTX, "GBP")


if __name__ == "__main__":
    unittest.main()
