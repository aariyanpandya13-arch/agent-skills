import unittest

from reader import CURRENT_POSITIONS, SyntheticReader
from reader.reader import StubTransport, StubResponse


class PositionRouteTests(unittest.TestCase):
    def test_official_path_is_stubbed_and_old_path_is_rejected(self):
        official = "/api/v0/equity/positions"
        self.assertEqual(CURRENT_POSITIONS.value, official)
        transport = StubTransport([StubResponse(200, [])])
        result = SyntheticReader(transport).read(CURRENT_POSITIONS)
        self.assertTrue(result.complete)
        self.assertEqual(transport.calls, [(CURRENT_POSITIONS, official, False)])

        old = SyntheticReader(StubTransport([])).read("/api/v0/equity/account/positions")
        self.assertEqual(old.failure, "route_not_allowed")


if __name__ == "__main__":
    unittest.main()
