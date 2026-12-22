"""AST source tripwires for the standalone bot, not runtime containment.

These deliberately lock the small reviewed transport/import surface of bot.py.
They catch ordinary direct edits that add a request verb, transport call, or
module import; they are not a proof against aliases, dynamic code, edits to
other components, or deployment/plugin bypasses. See docs/SOURCE_BOUNDARY_TESTS.md.
"""

import ast
from collections import Counter
from pathlib import Path
import unittest


BOT_SOURCE = Path(__file__).resolve().parents[1] / "bot.py"

# Exact import nodes currently reviewed in bot.py, including aliases, relative
# levels, grouping, and duplicates. A source import change requires review.
EXPECTED_IMPORTS = {
    ("import", None, 0, (("os", None),)),
    ("import", None, 0, (("sys", None),)),
    ("import", None, 0, (("requests", None),)),
    ("from", "__future__", 0, (("annotations", None),)),
    ("from", "dataclasses", 0, (("dataclass", None), ("field", None))),
    ("from", "decimal", 0, (("Decimal", None), ("InvalidOperation", None), ("ROUND_DOWN", None))),
    ("from", "typing", 0, (("Any", None),)),
    ("from", "requests.auth", 0, (("HTTPBasicAuth", None),)),
    ("from", "safety_state", 0, (("SafetyState", None),)),
}


def import_signature(node):
    if isinstance(node, ast.Import):
        return ("import", None, 0, tuple((a.name, a.asname) for a in node.names))
    if isinstance(node, ast.ImportFrom):
        return ("from", node.module, node.level, tuple((a.name, a.asname) for a in node.names))
    raise TypeError(f"not an import node: {type(node).__name__}")


class TestStandaloneBotSourceBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(BOT_SOURCE.read_text(encoding="utf-8"), filename=str(BOT_SOURCE))

    def test_import_surface_matches_reviewed_allowlist(self):
        imports = Counter(
            import_signature(node)
            for node in ast.walk(self.tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        )
        self.assertEqual(imports, Counter(EXPECTED_IMPORTS))

    def test_import_tripwire_includes_aliases(self):
        aliased = ast.parse("import requests as http").body[0]
        self.assertNotIn(import_signature(aliased), EXPECTED_IMPORTS)

    def test_only_direct_session_transport_call_is_the_reviewed_get_helper(self):
        parents = {
            child: node
            for node in ast.walk(self.tree)
            for child in ast.iter_child_nodes(node)
        }
        session_calls = []
        for node in ast.walk(self.tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            receiver = node.func.value
            if isinstance(receiver, ast.Name) and receiver.id == "session":
                parent = parents.get(node)
                while parent is not None and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    parent = parents.get(parent)
                function_name = parent.name if parent is not None else None
                session_calls.append((function_name, node.func.attr.lower()))

        self.assertEqual(session_calls, [("_get_list", "get")])

    def test_no_direct_known_write_or_raw_transport_calls(self):
        forbidden_methods = {
            "post", "put", "patch", "delete", "request", "send",
            "urlopen", "urlretrieve",
        }
        violations = [
            (node.lineno, node.func.attr)
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr.lower() in forbidden_methods
        ]
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
