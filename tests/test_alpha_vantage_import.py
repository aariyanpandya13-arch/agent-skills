"""Offline tests for strict Alpha Vantage daily JSON conversion."""
from datetime import date, timedelta
import json
import unittest

from research.alpha_vantage_import import (
    MAX_INPUT_BYTES,
    MAX_JSON_DEPTH,
    convert_alpha_vantage_daily,
)
from research.models import ResearchError


class AlphaVantageImportTests(unittest.TestCase):
    def setUp(self):
        self.older = (date.today() - timedelta(days=5)).isoformat()
        self.newer = (date.today() - timedelta(days=1)).isoformat()
        self.rows = {
            self.newer: {"1. open": "101.25", "2. high": "104.50",
                         "3. low": "99.75", "4. close": "103.10",
                         "5. volume": "12345"},
            self.older: {"1. open": "100.10", "2. high": "102.25",
                         "3. low": "98.50", "4. close": "101.00",
                         "5. volume": "100"},
        }

    def raw(self, *, rows=None, symbol="TSCO.LON"):
        document = {
            "Meta Data": {"1. Information": "Daily Prices (open, high, low, close)",
                          "2. Symbol": symbol, "3. Last Refreshed": self.newer},
            "Time Series (Daily)": self.rows if rows is None else rows,
        }
        return json.dumps(document).encode("utf-8")

    def convert(self, raw=None, *, symbol="TSCO.LON", unit="GBP"):
        return convert_alpha_vantage_daily(self.raw() if raw is None else raw,
                                           expected_symbol=symbol,
                                           quoted_price_unit=unit)

    def test_converts_and_sorts_provider_order_oldest_first(self):
        bars = self.convert()
        self.assertEqual([bar["date"] for bar in bars], [self.older, self.newer])
        self.assertEqual(bars[0], {"date": self.older, "open": 100.10,
                                   "high": 102.25, "low": 98.50, "close": 101.00})
        self.assertEqual(bars[1]["close"], 103.10)

    def test_gbx_conversion_uses_explicit_unit_and_fractional_pennies(self):
        rows = {
            self.older: {"1. open": "12345.67", "2. high": "12345.69",
                         "3. low": "12345.60", "4. close": "12345.68"},
            self.newer: {"1. open": "10.01", "2. high": "10.05",
                         "3. low": "9.99", "4. close": "10.02"},
        }
        bars = self.convert(self.raw(rows=rows), unit="GBX")
        self.assertAlmostEqual(bars[0]["open"], 123.4567)
        self.assertAlmostEqual(bars[0]["close"], 123.4568)
        self.assertAlmostEqual(bars[1]["close"], 0.1002)

    def test_requires_explicit_supported_unit(self):
        class UnitImpostor:
            def __eq__(self, other):
                return other in ("GBP", "GBX")

        class UnitSubclass(str):
            def __eq__(self, other):
                return other in ("GBP", "GBX")

        for unit in (None, "", "GBP/GBX", "USD", 1, UnitImpostor(), UnitSubclass("GBP")):
            with self.subTest(unit=unit), self.assertRaisesRegex(ResearchError, "explicitly GBP or GBX"):
                self.convert(unit=unit)

    def test_requires_exact_caller_expected_symbol_and_metadata_symbol(self):
        with self.assertRaisesRegex(ResearchError, "does not exactly match"):
            self.convert(symbol="OTHER.LON")
        with self.assertRaisesRegex(ResearchError, "expected_symbol"):
            self.convert(symbol="TSCO/LON")

        class SymbolSubclass(str):
            def __eq__(self, other):
                return True

        with self.assertRaisesRegex(ResearchError, "expected_symbol"):
            self.convert(symbol=SymbolSubclass("OTHER.LON"))
        with self.assertRaisesRegex(ResearchError, "2. Symbol"):
            self.convert(self.raw().replace(b'"2. Symbol": "TSCO.LON", ', b""))

    def test_rejects_provider_error_rate_limit_and_information_payloads(self):
        for field in ("Error Message", "Note", "Information"):
            raw = json.dumps({field: "provider response, not prices"}).encode()
            with self.subTest(field=field), self.assertRaisesRegex(ResearchError, "provider error"):
                self.convert(raw)

    def test_rejects_duplicate_json_keys_anywhere(self):
        raw = (b'{"Meta Data":{"2. Symbol":"TSCO.LON","2. Symbol":"TSCO.LON"},'
               b'"Time Series (Daily)":{}}')
        with self.assertRaisesRegex(ResearchError, "duplicate JSON key"):
            self.convert(raw)

    def test_rejects_boolean_numeric_nonfinite_and_invalid_price_values(self):
        for value in (True, 100.0, "NaN", "Infinity", "-Infinity", "0", "-1", "oops"):
            rows = {self.older: dict(self.rows[self.older]), self.newer: dict(self.rows[self.newer])}
            rows[self.newer]["1. open"] = value
            with self.subTest(value=value), self.assertRaises(ResearchError):
                self.convert(self.raw(rows=rows))
        raw = self.raw().replace(b'"101.25"', b'NaN')
        with self.assertRaisesRegex(ResearchError, "non-finite JSON number"):
            self.convert(raw)

    def test_rejects_invalid_dates_future_dates_and_duplicate_dates(self):
        bad = {"2026-02-30": self.rows[self.older], self.newer: self.rows[self.newer]}
        with self.assertRaisesRegex(ResearchError, "ISO YYYY-MM-DD"):
            self.convert(self.raw(rows=bad))
        future = (date.today() + timedelta(days=1)).isoformat()
        bad = {self.older: self.rows[self.older], future: self.rows[self.newer]}
        with self.assertRaisesRegex(ResearchError, "in the future"):
            self.convert(self.raw(rows=bad))

    def test_rejects_malformed_and_inconsistent_ohlc(self):
        rows = {self.older: dict(self.rows[self.older]), self.newer: dict(self.rows[self.newer])}
        rows[self.newer]["3. low"] = "105"
        with self.assertRaisesRegex(ResearchError, "inconsistent OHLC"):
            self.convert(self.raw(rows=rows))
        rows[self.newer]["unexpected"] = "1"
        with self.assertRaisesRegex(ResearchError, "exactly OHLC"):
            self.convert(self.raw(rows=rows))
        rows[self.newer].pop("unexpected")
        rows[self.newer].pop("4. close")
        with self.assertRaisesRegex(ResearchError, "exactly OHLC"):
            self.convert(self.raw(rows=rows))

    def test_rejects_stale_gaps_and_too_few_bars(self):
        gap_day = (date.today() - timedelta(days=20)).isoformat()
        rows = {gap_day: self.rows[self.older], self.newer: self.rows[self.newer]}
        with self.assertRaisesRegex(ResearchError, "stale/missing-data gap"):
            self.convert(self.raw(rows=rows))
        with self.assertRaisesRegex(ResearchError, "at least two"):
            self.convert(self.raw(rows={self.newer: self.rows[self.newer]}))

    def test_rejects_invalid_volume_and_bounded_or_deep_input(self):
        rows = {self.older: dict(self.rows[self.older]), self.newer: dict(self.rows[self.newer])}
        rows[self.newer]["5. volume"] = True
        with self.assertRaisesRegex(ResearchError, "volume"):
            self.convert(self.raw(rows=rows))
        with self.assertRaisesRegex(ResearchError, "exceeds"):
            self.convert(b" " * (MAX_INPUT_BYTES + 1))
        nested = b'{"x":' + b"[" * (MAX_JSON_DEPTH + 1) + b"0" + b"]" * (MAX_JSON_DEPTH + 1) + b"}"
        with self.assertRaisesRegex(ResearchError, "nesting exceeds"):
            self.convert(nested)

    def test_rejects_wrong_input_types_and_non_object_json(self):
        with self.assertRaisesRegex(ResearchError, "raw input must be bytes"):
            self.convert("{}")
        with self.assertRaisesRegex(ResearchError, "top-level JSON"):
            self.convert(b"[]")
        with self.assertRaisesRegex(ResearchError, "invalid JSON"):
            self.convert(b"{broken")


if __name__ == "__main__":
    unittest.main()
