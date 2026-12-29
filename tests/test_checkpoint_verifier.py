"""Adversarial tests for the offline, comparison-only checkpoint prototype."""
import unittest
from checkpoints.verifier import (
    MAX_CONTAINER_ITEMS, MAX_NESTING, MAX_RECORDS, MAX_SERIALIZED_BYTES, MAX_SEQUENCE,
    fingerprint_records, verify_checkpoint,
)


class CheckpointVerifierTests(unittest.TestCase):
    def setUp(self):
        self.identity = "ledger-local-id-7"
        self.old_fp = fingerprint_records([{"seq": 1, "amount": 10}])
        self.new_fp = fingerprint_records([{"seq": 1, "amount": 10},
                                           {"seq": 2, "amount": 20}])
        self.current = {"identity": self.identity, "sequence": 2,
                        "fingerprint": self.new_fp}

    def test_matching_claims_are_only_a_match_not_authorization(self):
        result = verify_checkpoint(self.current, dict(self.current))
        self.assertEqual(result["code"], "MATCH_ONLY")
        self.assertTrue(result["matches"])
        self.assertIn("no operation is authorized", result["detail"])

    def test_same_identity_older_valid_same_file_rollback_fails(self):
        old = {"identity": self.identity, "sequence": 1, "fingerprint": self.old_fp}
        self.assertEqual(verify_checkpoint(old, self.current)["code"], "LOCAL_BEHIND_WITNESS")

    def test_local_newer_than_witness_fails_closed(self):
        old = {"identity": self.identity, "sequence": 1, "fingerprint": self.old_fp}
        self.assertEqual(verify_checkpoint(self.current, old)["code"], "LOCAL_AHEAD_OF_WITNESS")

    def test_same_sequence_modified_content_and_identity_mismatch_fail(self):
        changed = dict(self.current, fingerprint=self.old_fp)
        other = dict(self.current, identity="another-ledger")
        self.assertEqual(verify_checkpoint(changed, self.current)["code"], "FINGERPRINT_MISMATCH")
        self.assertEqual(verify_checkpoint(other, self.current)["code"], "IDENTITY_MISMATCH")

    def test_missing_malformed_witness_and_zero_sequence_fail(self):
        self.assertEqual(verify_checkpoint(self.current, None)["code"], "WITNESS_MISSING")
        self.assertEqual(verify_checkpoint(self.current, {"identity": self.identity})["code"], "INVALID_WITNESS")
        zero = dict(self.current, sequence=0)
        self.assertEqual(verify_checkpoint(zero, zero)["code"], "INVALID_LOCAL_CLAIM")

    def test_bool_extra_fields_controls_identity_and_huge_sequence_fail(self):
        for bad in (dict(self.current, sequence=True),
                    dict(self.current, timestamp="unexpected"),
                    dict(self.current, identity="\x00\x01\x7f"),
                    dict(self.current, sequence=MAX_SEQUENCE + 1)):
            result = verify_checkpoint(bad, self.current)
            self.assertFalse(result["matches"])
            self.assertEqual(result["code"], "INVALID_LOCAL_CLAIM")

    def test_bad_fingerprint_fails_closed(self):
        bad = dict(self.current, fingerprint="sha256-looking-but-not-valid")
        self.assertEqual(verify_checkpoint(bad, self.current)["code"], "INVALID_LOCAL_CLAIM")

    def test_canonical_keys_are_order_independent_but_bool_int_values_distinct(self):
        a = fingerprint_records([{"b": 2, "a": {"y": 1, "x": 0}}])
        b = fingerprint_records([{"a": {"x": 0, "y": 1}, "b": 2}])
        self.assertEqual(a, b)
        self.assertNotEqual(fingerprint_records([{"v": True}]), fingerprint_records([{"v": 1}]))

    def test_non_string_keys_rejected_recursively_including_bool_int_keys(self):
        for record in ({1: "x"}, {True: "x"}, {"nested": {1: "x"}}):
            with self.assertRaises(ValueError):
                fingerprint_records([record])

    def test_tuple_and_non_json_native_values_rejected(self):
        with self.assertRaises(ValueError):
            fingerprint_records([{"v": (1, 2)}])
        with self.assertRaises(ValueError):
            fingerprint_records([{"v": float("nan")}])

    def test_record_count_byte_and_nesting_limits(self):
        with self.assertRaises(ValueError):
            fingerprint_records([{}] * (MAX_RECORDS + 1))
        with self.assertRaises(ValueError):
            fingerprint_records([{"items": [0] * (MAX_CONTAINER_ITEMS + 1)}])
        with self.assertRaises(ValueError):
            fingerprint_records([{"text": "x" * MAX_SERIALIZED_BYTES}])
        nested = value = {}
        for _ in range(MAX_NESTING + 2):
            value["x"] = {}
            value = value["x"]
        with self.assertRaises(ValueError):
            fingerprint_records([nested])

    def test_string_key_order_canonical_and_invalid_records_do_not_escape(self):
        with self.assertRaises(ValueError):
            fingerprint_records(["not an object"])
        with self.assertRaises(ValueError):
            fingerprint_records([{"v": object()}])


if __name__ == "__main__":
    unittest.main()
