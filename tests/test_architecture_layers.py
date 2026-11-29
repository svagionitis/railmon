"""Architectural & CI governance tests enforcing 4-layer acyclicity and M-3 invariants."""

import ast
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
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

    def test_tc_m3_01_relative_imports_and_intrapackage_cycles(self) -> None:
        """TC-M3-01: check_architecture catches relative-import violations and intra-package runtime cycles."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "railmon"
            (pkg / "storage").mkdir(parents=True)
            (pkg / "tui").mkdir(parents=True)
            (pkg / "http" / "web").mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "storage" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "tui" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "tui" / "renderer.py").write_text("X = 1\n", encoding="utf-8")
            # Relative upward layer violation: railmon.storage -> railmon.tui
            (pkg / "storage" / "bad_rel.py").write_text(
                "from ..tui import renderer\n_ = renderer\n",
                encoding="utf-8",
            )
            # Intra-package runtime cycle: storage.a <-> storage.b
            (pkg / "storage" / "a.py").write_text(
                "from . import b\n_ = b\n",
                encoding="utf-8",
            )
            (pkg / "storage" / "b.py").write_text(
                "from railmon.storage import a\n_ = a\n",
                encoding="utf-8",
            )
            # Valid PEP 484 TYPE_CHECKING cycle must NOT trigger ARCH-01
            (pkg / "http" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "http" / "web" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "http" / "web" / "daemon.py").write_text(
                "from railmon.http.web.handler import H\nclass D:\n    h = H\n",
                encoding="utf-8",
            )
            (pkg / "http" / "web" / "handler.py").write_text(
                "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
                "    from railmon.http.web.daemon import D\nclass H:\n    pass\n",
                encoding="utf-8",
            )

            violations = check_architecture(pkg, repo_root=root)
            arch02 = [v for v in violations if v.rule_id == "ARCH-02"]
            arch01 = [v for v in violations if v.rule_id == "ARCH-01"]

            self.assertTrue(
                any("railmon.tui" in v.message for v in arch02),
                f"Expected relative-import ARCH-02 violation, got: {violations}",
            )
            self.assertTrue(
                any("railmon.storage.a" in v.message and "railmon.storage.b" in v.message for v in arch01),
                f"Expected intra-package ARCH-01 cycle violation, got: {violations}",
            )
            self.assertFalse(
                any("railmon.http.web.daemon" in v.message for v in arch01),
                f"TYPE_CHECKING edge must not trigger ARCH-01 cycle: {arch01}",
            )

    def test_tc_m3_02_arch04_reports_exact_line_number(self) -> None:
        """TC-M3-02: ARCH-04 undefined global violations report exact AST line numbers."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "railmon"
            (pkg / "domain").mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "domain" / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "domain" / "undef.py").write_text(
                '"""Docstring."""\n\n\n\ndef f() -> int:\n    x = 1\n    return x + MISSING_GLOBAL\n',
                encoding="utf-8",
            )
            violations = check_architecture(pkg, repo_root=root)
            arch04 = [v for v in violations if v.rule_id == "ARCH-04"]
            self.assertEqual(len(arch04), 1, f"Expected 1 ARCH-04 violation, got: {violations}")
            self.assertEqual(arch04[0].line, 7)

    def test_tc_m3_03_pep561_py_typed_packaged(self) -> None:
        """TC-M3-03: railmon/py.typed exists and is declared in pyproject.toml package-data."""
        py_typed = RAILMON_ROOT / "py.typed"
        self.assertTrue(py_typed.is_file(), "PEP 561 marker railmon/py.typed is missing")
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"railmon" = ["py.typed"]', pyproject)

    def test_tc_m3_04_ci_supply_chain_and_governance_parity(self) -> None:
        """TC-M3-04: CI workflow pins action SHAs, verifies promtool SHA-256, and enforces black/mypy/coverage."""
        ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        uses_matches = re.findall(r"uses:\s*([^\s#]+)", ci_text)
        self.assertGreater(len(uses_matches), 0)
        sha_pat = re.compile(r"^[^@]+@[0-9a-f]{40}$")
        for ref in uses_matches:
            self.assertRegex(ref, sha_pat, f"GitHub Action '{ref}' must be pinned to a 40-char SHA")

        self.assertIn("sha256sum -c", ci_text)
        self.assertIn("black --check --diff railmon scripts tests", ci_text)
        self.assertIn("--cov-fail-under=", ci_text)
        self.assertIn("railmon/py.typed", ci_text)
        for tier1 in (
            "railmon/domain",
            "railmon/topology",
            "railmon/safety",
            "railmon/storage",
            "railmon/alerts",
            "railmon/http/base.py",
            "railmon/store/listeners.py",
        ):
            self.assertIn(tier1, ci_text, f"Expected Tier-1 mypy target '{tier1}' in ci.yml")

    def test_tc_m3_05_mccabe_ratchet_and_zero_bare_type_ignores(self) -> None:
        """TC-M3-05: pyproject.toml ratchets max-complexity <= 20 and railmon/ has 0 bare type ignores."""
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r"max-complexity\s*=\s*(\d+)", pyproject)
        self.assertIsNotNone(m)
        assert m is not None
        self.assertLessEqual(int(m.group(1)), 20)
        self.assertIn("fail_under = 70", pyproject)

        bare_pat = re.compile(r"#\s*type:\s*ignore(?!\[)")
        bare_hits = []
        for py_file in sorted(RAILMON_ROOT.rglob("*.py")):
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if bare_pat.search(line):
                    bare_hits.append(f"{py_file.relative_to(REPO_ROOT)}:{lineno}")
        self.assertEqual(bare_hits, [], f"Bare '# type: ignore' comments found: {bare_hits}")

    def test_tc_m3_06_legacy_shims_emit_deprecation_warning(self) -> None:
        """TC-M3-06: Legacy top-level shims emit DeprecationWarning; canonical railmon.* emits none."""
        shim_targets = [
            ("train_tracker", "railmon.cli"),
            ("railmon_http", "railmon.http.base"),
            ("railmon_watchdog", "railmon.alerts"),
            ("tui", "railmon.tui"),
            ("storage", "railmon.storage"),
            ("server", "railmon.http.web"),
            ("exporter", "railmon.http.metrics"),
            ("gtfs_rt", "railmon.http.gtfs_rt"),
        ]
        probe_script = (
            "import importlib, json, sys, warnings\n"
            "sys.modules['curses'] = None\n"
            "sys.modules['_curses'] = None\n"
            "out = {}\n"
            "for name in sys.argv[1:]:\n"
            "    with warnings.catch_warnings(record=True) as caught:\n"
            "        warnings.simplefilter('always', DeprecationWarning)\n"
            "        importlib.import_module(name)\n"
            "        out[name] = [str(w.message) for w in caught if issubclass(w.category, DeprecationWarning)]\n"
            "print(json.dumps(out))\n"
        )
        shim_names = [legacy for legacy, _ in shim_targets]
        shim_res = subprocess.run(
            [sys.executable, "-c", probe_script, *shim_names],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(shim_res.returncode, 0, f"Importing legacy shims failed: {shim_res.stderr}")
        parsed = json.loads(shim_res.stdout)
        for legacy_mod, canonical_mod in shim_targets:
            joined = "\n".join(parsed.get(legacy_mod, []))
            self.assertIn(canonical_mod, joined, f"{legacy_mod} warning missing '{canonical_mod}'")
            self.assertIn("v1.0.0", joined, f"{legacy_mod} warning missing 'v1.0.0'")

        clean_probe = (
            "import sys; sys.modules['curses'] = None; sys.modules['_curses'] = None; "
            "import railmon.domain, railmon.topology, railmon.safety, railmon.store, "
            "railmon.storage, railmon.ingestion, railmon.alerts, railmon.http.base, "
            "railmon.http.web, railmon.http.metrics, railmon.http.gtfs_rt"
        )
        clean_res = subprocess.run(
            [sys.executable, "-W", "error::DeprecationWarning", "-c", clean_probe],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            clean_res.returncode,
            0,
            f"Canonical railmon.* imports triggered DeprecationWarning:\n{clean_res.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
