"""Tests for the isolated, local operator veto signal."""
import multiprocessing
import os
import stat
import tempfile
import unittest
from pathlib import Path

from operator_latch import LatchError, OperatorLatch


def _latch_in_child(directory: str, reason: str, results, barrier=None) -> None:
    try:
        if barrier is not None:
            barrier.wait(timeout=10)
        OperatorLatch(directory).latch(reason)
        results.put(None)
    except Exception as exc:  # return child errors to the test process
        results.put(f"{type(exc).__name__}: {exc}")


class OperatorLatchTests(unittest.TestCase):
    def test_absence_is_only_no_veto_and_latch_is_sticky(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(Path(directory) / "private")
            self.assertFalse(latch.must_stop())
            first = latch.latch("uncertain external state")
            second = latch.latch("operator requested stop")
            self.assertTrue(latch.must_stop())
            self.assertTrue(first["latched"])
            self.assertEqual(len(second["events"]), 2)
            self.assertEqual(
                [event["reason"] for event in latch.load()["events"]],
                ["uncertain external state", "operator requested stop"],
            )
            self.assertEqual(stat.S_IMODE(os.stat(latch.directory).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(latch.lock_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(latch.state_path).st_mode), 0o600)

    def test_concurrent_process_latches_are_all_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            target = str(Path(directory) / "private")
            latch = OperatorLatch(target)
            ctx = multiprocessing.get_context("fork")
            results = ctx.Queue()
            first_use_barrier = ctx.Barrier(8)
            processes = [
                ctx.Process(target=_latch_in_child, args=(target, f"writer-{i}", results, first_use_barrier))
                for i in range(8)
            ]
            for process in processes:
                process.start()
            for process in processes:
                process.join(10)
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join()
                    self.fail("A latch writer did not exit.")
                self.assertEqual(process.exitcode, 0)
            errors = [results.get(timeout=2) for _ in processes]
            self.assertEqual(errors, [None] * len(processes))
            state = latch.load()
            self.assertTrue(state["latched"])
            self.assertEqual(len(state["events"]), len(processes))
            self.assertEqual({event["reason"] for event in state["events"]},
                             {f"writer-{i}" for i in range(len(processes))})
            self.assertEqual(len({event["id"] for event in state["events"]}), len(processes))

    def test_corruption_is_a_veto(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(directory)
            latch.latch("stop")
            latch.state_path.write_text("{invalid", encoding="utf-8")
            os.chmod(latch.state_path, 0o600)
            self.assertTrue(latch.must_stop())
            with self.assertRaises(LatchError):
                latch.load()

    def test_bad_permissions_and_symlinks_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(Path(directory) / "private")
            latch.latch("stop")
            os.chmod(latch.state_path, 0o644)
            self.assertTrue(latch.must_stop())
            with self.assertRaises(LatchError):
                latch.load()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir(mode=0o700)
            os.chmod(real, 0o700)
            link = root / "alias"
            link.symlink_to(real, target_is_directory=True)
            self.assertTrue(OperatorLatch(link).must_stop())

    def test_reason_validation_and_state_capacity_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(directory)
            for reason in ("", "  ", "x" * 501, None):
                with self.subTest(reason=repr(reason)), self.assertRaises(ValueError):
                    latch.latch(reason)
            latch.latch("stop")
            state = latch.load()
            state["events"] = state["events"] * (latch.MAX_EVENTS + 1)
            # Exercise validation without exposing or adding a public reset/write API.
            latch._atomic_write(state)
            self.assertTrue(latch.must_stop())
            with self.assertRaises(LatchError):
                latch.load()

    def test_version_rejects_bool_and_float_lookalikes(self):
        for version in (True, 1.0):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                latch = OperatorLatch(directory)
                latch.load()  # materialize the private directory and lock
                latch._atomic_write({
                    "version": version,
                    "latched": True,
                    "events": [{"id": "x", "at": "now", "reason": "stop"}],
                })
                self.assertTrue(latch.must_stop())
                with self.assertRaisesRegex(LatchError, "schema is invalid"):
                    latch.load()

    def test_public_latch_rejects_oversize_without_replacing_existing_sticky_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(directory)
            # Reproduce the review boundary: 2,712 valid 500-NUL reasons, with
            # a serialized prior latch just 352 bytes below the 8 MiB ceiling.
            prior = {
                "version": 1,
                "latched": True,
                "events": [
                    {"id": "x" * 62, "at": "x", "reason": "\0" * 500}
                    for _ in range(2712)
                ],
            }
            latch._atomic_write(prior)
            original_bytes = latch.state_path.read_bytes()
            self.assertEqual(len(original_bytes), latch.MAX_STATE_BYTES - 352)
            self.assertTrue(latch.must_stop())

            with self.assertRaisesRegex(LatchError, "would exceed the size limit"):
                latch.latch("\0" * 500)

            self.assertEqual(latch.state_path.read_bytes(), original_bytes)
            self.assertTrue(latch.must_stop())
            self.assertEqual(len(latch.load()["events"]), 2712)

    def test_oversized_latch_state_is_bounded_and_vetoes(self):
        with tempfile.TemporaryDirectory() as directory:
            latch = OperatorLatch(directory)
            latch.latch("stop")
            with latch.state_path.open("ab") as handle:
                handle.write(b" " * (latch.MAX_STATE_BYTES + 1))
            self.assertTrue(latch.must_stop())
            with self.assertRaisesRegex(LatchError, "size limit"):
                latch.load()

    def test_no_clear_or_authorize_api(self):
        names = set(dir(OperatorLatch))
        self.assertFalse(any("clear" in name.lower() or "reset" in name.lower()
                             or "authorize" in name.lower() or "arm" == name.lower()
                             for name in names))


if __name__ == "__main__":
    unittest.main()
