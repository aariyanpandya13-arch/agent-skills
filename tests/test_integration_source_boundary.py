"""AST tripwires for the two offline integration adapters.

These tests lock their import/API surface and transitively reachable local
modules. They are review guards, not runtime containment: dynamic imports,
monkeypatching, dependency edits that preserve these imports, or arbitrary code
injected at runtime are outside this check.
"""

import ast
from collections import Counter
from pathlib import Path
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ROOT_MODULES = {
    "integration.offline_research_safety",
    "integration.offline_safety_review",
}

# Exact reachable local source modules, including the read-only snapshot,
# synthetic research and safety-evidence helpers used transitively today.
EXPECTED_LOCAL_MODULES = {
    "broker.snapshot_evidence",
    "broker_mapping",
    "broker_mapping.mapping",
    "integration.offline_research_safety",
    "integration.offline_safety_review",
    "integration.snapshot_gap_report",
    "operator_latch",
    "reader._snapshot_support",
    "reader.demo_snapshot",
    "research._costed_actions_engine",
    "research._costed_actions_support",
    "research._costed_simulation",
    "research.corporate_actions",
    "research.costed_actions_simulation",
    "research.costed_holdout",
    "research.models",
    "research.validation",
    "safety.preflight_evidence",
}

# Exact imported module names across that closure. Any network, credential,
# extra broker/execution, or otherwise unreviewed import fails this allowlist.
EXPECTED_IMPORT_MODULES = {
    "__future__",
    "broker.snapshot_evidence",
    "broker_mapping",
    "broker_mapping.mapping",
    "collections.abc",
    "contextlib",
    "dataclasses",
    "datetime",
    "decimal",
    "fcntl",
    "integration.snapshot_gap_report",
    "json",
    "math",
    "operator_latch",
    "os",
    "pathlib",
    "re",
    "reader._snapshot_support",
    "reader.demo_snapshot",
    "research._costed_actions_engine",
    "research._costed_actions_support",
    "research._costed_simulation",
    "research.corporate_actions",
    "research.costed_actions_simulation",
    "research.costed_holdout",
    "research.models",
    "research.validation",
    "safety.preflight_evidence",
    "stat",
    "tempfile",
    "threading",
    "types",
    "typing",
    "uuid",
}

# The roots' imported names are reviewed too, so aliasing or swapping one of
# their callable dependencies cannot silently preserve the module-level set.
EXPECTED_ROOT_IMPORTS = {
    "integration.offline_research_safety": {
        ("from", "__future__", 0, (("annotations", None),)),
        ("from", "collections.abc", 0, (("Mapping", None), ("Sequence", None))),
        ("from", "pathlib", 0, (("Path", None),)),
        ("from", "typing", 0, (("Any", None),)),
        ("from", "operator_latch", 0, (("OperatorLatch", None),)),
        ("from", "research.corporate_actions", 0, (("CashDividend", None), ("Split", None))),
        ("from", "research.costed_actions_simulation", 0, (("run_costed_actions_simulation", None),)),
        ("from", "research.costed_holdout", 0, (("TradingCosts", None),)),
        ("from", "safety.preflight_evidence", 0, (("GATE_BINDINGS", None), ("assess_preflight", None))),
    },
    "integration.offline_safety_review": {
        ("from", "__future__", 0, (("annotations", None),)),
        ("from", "collections.abc", 0, (("Mapping", None),)),
        ("from", "dataclasses", 0, (("dataclass", None),)),
        ("from", "datetime", 0, (("datetime", None), ("timezone", None))),
        ("from", "typing", 0, (("Any", None),)),
        ("from", "broker.snapshot_evidence", 0, (("SnapshotEvidence", None), ("evaluate_snapshot", None))),
        ("from", "integration.snapshot_gap_report", 0, (("SnapshotGapReport", None), ("build_gap_report", None))),
        ("from", "safety.preflight_evidence", 0, (("assess_preflight", None),)),
    },
}

# Explicit semantic tripwire, applied to AST import/name/call nodes only (not
# prose, docstrings, or harmless occurrences of these words in comments).
ORDER_EXECUTION_NAMES = {
    "place_order",
    "submit_order",
    "send_order",
    "create_order",
    "execute_order",
    "cancel_order",
    "modify_order",
    "replace_order",
    "place_trade",
    "submit_trade",
    "execute_trade",
    "place_market_order",
    "place_limit_order",
    "market_order",
    "limit_order",
    "update_order",
    "delete_order",
    "open_position",
    "close_position",
}

DYNAMIC_OR_NETWORK_CALL_NAMES = {
    "urlopen", "connect", "send", "eval", "exec", "__import__",
    "import_module", "system", "popen",
}


def _module_path(module_name):
    candidate = REPOSITORY_ROOT.joinpath(*module_name.split(".")).with_suffix(".py")
    if candidate.is_file():
        return candidate
    package_init = REPOSITORY_ROOT.joinpath(*module_name.split("."), "__init__.py")
    return package_init if package_init.is_file() else None


def _import_from_base(current_module, current_path, node):
    if node.level == 0:
        return node.module or ""
    package_parts = (
        current_module.split(".")
        if current_path.name == "__init__.py"
        else current_module.split(".")[:-1]
    )
    if node.level > 1:
        package_parts = package_parts[: -(node.level - 1)]
    return ".".join(package_parts + (node.module.split(".") if node.module else []))


def _import_signature(node):
    if isinstance(node, ast.Import):
        return ("import", None, 0, tuple((alias.name, alias.asname) for alias in node.names))
    return (
        "from",
        node.module,
        node.level,
        tuple((alias.name, alias.asname) for alias in node.names),
    )


def _load_closure():
    trees = {}
    pending = list(ROOT_MODULES)
    imported_modules = set()
    while pending:
        module = pending.pop()
        if module in trees:
            continue
        path = _module_path(module)
        if path is None:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        trees[module] = tree
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                candidates = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = _import_from_base(module, path, node)
                candidates = [base] if base else []
                # ``from package import child`` can load a local child module;
                # include it when that source module actually exists.
                for alias in node.names:
                    child = f"{base}.{alias.name}" if base and alias.name != "*" else ""
                    if child and _module_path(child) is not None:
                        candidates.append(child)
            else:
                continue
            for imported in candidates:
                if not imported:
                    continue
                imported_modules.add(imported)
                if _module_path(imported) is not None and imported not in trees:
                    pending.append(imported)
    return trees, imported_modules


class TestIntegrationSourceBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trees, cls.imported_modules = _load_closure()

    def test_reachable_local_dependency_set_matches_reviewed_allowlist(self):
        local_modules = {module for module in self.trees if _module_path(module)}
        self.assertEqual(local_modules, EXPECTED_LOCAL_MODULES)

    def test_import_module_set_matches_narrow_reviewed_allowlist(self):
        self.assertEqual(self.imported_modules, EXPECTED_IMPORT_MODULES)
        forbidden_roots = {
            "http", "https", "urllib", "socket", "requests", "httpx", "aiohttp",
            "keyring", "keyrings", "credentials", "broker_client", "broker_execution",
            "broker_orders", "trading212",
        }
        forbidden = {
            imported
            for imported in self.imported_modules
            if imported.split(".", 1)[0].lower() in forbidden_roots
        }
        self.assertEqual(forbidden, set())

    def test_integration_roots_keep_the_reviewed_imported_api(self):
        for module, expected in EXPECTED_ROOT_IMPORTS.items():
            actual = Counter(
                _import_signature(node)
                for node in ast.walk(self.trees[module])
                if isinstance(node, (ast.Import, ast.ImportFrom))
            )
            self.assertEqual(actual, Counter(expected), module)

    def test_no_order_execution_imports_or_calls(self):
        violations = []
        for module, tree in self.trees.items():
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported_name = alias.name.rsplit(".", 1)[-1].lower()
                        if imported_name in ORDER_EXECUTION_NAMES | DYNAMIC_OR_NETWORK_CALL_NAMES:
                            violations.append((module, node.lineno, "sensitive-import", alias.name))
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name.lower() in ORDER_EXECUTION_NAMES | DYNAMIC_OR_NETWORK_CALL_NAMES:
                            violations.append((module, node.lineno, "sensitive-from-import", alias.name))
                elif isinstance(node, ast.Call):
                    function = node.func
                    called_name = (
                        function.id
                        if isinstance(function, ast.Name)
                        else function.attr
                        if isinstance(function, ast.Attribute)
                        else None
                    )
                    if called_name is not None and called_name.lower() in ORDER_EXECUTION_NAMES:
                        violations.append((module, node.lineno, "order-call", called_name))
                    if called_name is not None and called_name.lower() in DYNAMIC_OR_NETWORK_CALL_NAMES:
                        violations.append((module, node.lineno, "network-or-dynamic-call", called_name))
        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
