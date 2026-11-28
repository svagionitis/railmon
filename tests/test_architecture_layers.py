"""Architectural governance tests enforcing 4-layer acyclicity and invariants (TC-ARCH-01..05)."""

import ast
from pathlib import Path
import unittest

from scripts.check_architecture import RAILMON_ROOT, check_architecture

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestArchitectureLayers(unittest.TestCase):
    """Verify the Phase 3 4-layer acyclic railmon/ package invariants."""

    def test_tc_arch_01_to_04_full_architecture_gate(self) -> None:
        """TC-ARCH-01..04: Zero cycles, strict layer boundaries, zero monkey-patching, zero undefined globals."""
        violations = check_architecture(RAILMON_ROOT)
        formatted = "\n".join(f"[{v.rule_id}] {v.filepath}:{v.line} - {v.message}" for v in violations)
        self.assertEqual(violations, [], f"Architectural governance violations found:\n{formatted}")

    def test_tc_arch_05_storage_has_zero_tui_imports_and_http_base_is_leaf(self) -> None:
        """TC-ARCH-05: railmon.storage never imports tui; railmon.http.base has 0 internal imports."""
        for py_file in sorted((RAILMON_ROOT / "storage").rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(
                        "tui",
                        node.module.split("."),
                        f"Storage module {py_file.name} must not import tui ({node.module})",
                    )

        http_base = RAILMON_ROOT / "http" / "base.py"
        tree = ast.parse(http_base.read_text(encoding="utf-8"), filename=str(http_base))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(
                        alias.name.startswith("railmon"),
                        f"railmon/http/base.py must remain a pure-stdlib leaf (found {alias.name})",
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertFalse(
                    node.module.startswith("railmon"),
                    f"railmon/http/base.py must remain a pure-stdlib leaf (found {node.module})",
                )


if __name__ == "__main__":
    unittest.main()
