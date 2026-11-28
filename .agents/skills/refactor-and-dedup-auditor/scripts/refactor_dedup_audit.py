#!/usr/bin/env python3
"""Zero-dependency AST post-refactoring duplication & dead-code auditor for railmon.

Checks:
  1. DEDUP-01: Duplicate top-level class/function definitions across railmon/ modules.
  2. DEDUP-02: Public classes/functions defined in railmon/ modules that are never
     referenced outside their own module and package __init__.py re-exports.
  3. DEDUP-03: Duplicate GIS JSON data assets shipped in both railmon/topology/data/
     and legacy tui/data/.
"""

import argparse
import ast
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Dict, List, Optional, Sequence, Set, Tuple

REPO_ROOT: Path = Path(__file__).resolve().parents[4]
RAILMON_ROOT: Path = REPO_ROOT / "railmon"
TESTS_ROOT: Path = REPO_ROOT / "tests"
TOPOLOGY_DATA_DIR: Path = RAILMON_ROOT / "topology" / "data"
LEGACY_TUI_DATA_DIR: Path = REPO_ROOT / "tui" / "data"


@dataclass(frozen=True)
class DedupFinding:
    """Represents a single post-refactoring duplication or dead-code finding."""

    rule_id: str
    symbol: str
    locations: Tuple[str, ...]
    message: str


def _collect_top_level_defs(railmon_dir: Path) -> Dict[str, List[str]]:
    """Collect top-level public class and function definitions across railmon/."""
    defs: Dict[str, List[str]] = defaultdict(list)
    for py_file in sorted(railmon_dir.rglob("*.py")):
        if py_file.name == "__init__.py" or py_file.name == "__main__.py":
            continue
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not node.name.startswith("_"):
                    defs[node.name].append(f"{rel}:{node.lineno}")
    return defs


def _collect_name_references(search_roots: Sequence[Path]) -> Dict[str, Set[str]]:
    """Map identifier names to the set of repo-relative files referencing them."""
    refs: Dict[str, Set[str]] = defaultdict(set)
    for root in search_roots:
        if not root.exists():
            continue
        for py_file in sorted(root.rglob("*.py")):
            rel = py_file.relative_to(REPO_ROOT).as_posix()
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    refs[node.id].add(rel)
                elif isinstance(node, ast.Attribute):
                    refs[node.attr].add(rel)
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        refs[alias.name].add(rel)
    return refs


def _check_duplicate_defs(defs: Dict[str, List[str]]) -> List[DedupFinding]:
    """Flag public top-level classes/functions defined in multiple railmon/ modules."""
    findings: List[DedupFinding] = []
    for name in sorted(defs.keys()):
        locs = defs[name]
        if len(locs) > 1:
            findings.append(
                DedupFinding(
                    rule_id="DEDUP-01",
                    symbol=name,
                    locations=tuple(locs),
                    message=f"Duplicate top-level definition '{name}' across {len(locs)} modules",
                )
            )
    return findings


def _check_unreferenced_modules(railmon_dir: Path, refs: Dict[str, Set[str]]) -> List[DedupFinding]:
    """Flag railmon/ leaf modules whose public classes are never referenced in runtime/tests."""
    findings: List[DedupFinding] = []
    for py_file in sorted(railmon_dir.rglob("*.py")):
        if py_file.name in ("__init__.py", "__main__.py", "_version.py"):
            continue
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel)
        pub_classes = [
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_")
        ]
        if not pub_classes:
            continue
        external_uses = 0
        for cls_name in pub_classes:
            for ref_file in refs.get(cls_name, set()):
                if ref_file != rel and not ref_file.endswith("/__init__.py"):
                    external_uses += 1
        if external_uses == 0:
            findings.append(
                DedupFinding(
                    rule_id="DEDUP-02",
                    symbol=", ".join(pub_classes),
                    locations=(rel,),
                    message=f"Module '{rel}' defines public class(es) with zero non-__init__ references",
                )
            )
    return findings


def _check_duplicate_json_assets(
    canonical_dir: Path = TOPOLOGY_DATA_DIR,
    legacy_dir: Path = LEGACY_TUI_DATA_DIR,
) -> List[DedupFinding]:
    """Flag duplicate GIS JSON datasets present in both railmon/topology/data/ and tui/data/."""
    findings: List[DedupFinding] = []
    if not canonical_dir.exists() or not legacy_dir.exists():
        return findings
    canonical_files = {p.name for p in canonical_dir.glob("*.json")}
    legacy_files = {p.name for p in legacy_dir.glob("*.json")}
    for name in sorted(canonical_files & legacy_files):
        findings.append(
            DedupFinding(
                rule_id="DEDUP-03",
                symbol=name,
                locations=(
                    f"railmon/topology/data/{name}",
                    f"tui/data/{name}",
                ),
                message=f"Duplicate packaged GIS asset '{name}' exists in both canonical and legacy data dirs",
            )
        )
    return findings


def run_audit(railmon_dir: Path = RAILMON_ROOT) -> List[DedupFinding]:
    """Execute all post-refactoring duplication and dead-code checks."""
    defs = _collect_top_level_defs(railmon_dir)
    refs = _collect_name_references((railmon_dir, TESTS_ROOT))
    findings: List[DedupFinding] = []
    findings.extend(_check_duplicate_defs(defs))
    findings.extend(_check_unreferenced_modules(railmon_dir, refs))
    findings.extend(_check_duplicate_json_assets())
    return findings


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for the post-refactoring duplication and dead-code auditor."""
    parser = argparse.ArgumentParser(
        description="Audit railmon/ for duplicate definitions, unwired stubs, and duplicate assets."
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any duplication or dead-code finding is reported.",
    )
    args = parser.parse_args(argv)

    findings = run_audit(RAILMON_ROOT)
    print("=" * 78)
    print("  RAILMON POST-REFACTOR DEDUP & DEAD-CODE AUDITOR")
    print("=" * 78)
    print(f"  Findings : {len(findings)}")
    for item in findings:
        loc_str = ", ".join(item.locations)
        print(f"  [{item.rule_id}] {item.symbol} ({loc_str}) - {item.message}")
    print("-" * 78)
    if findings:
        print("  RESULT: FAILED" if args.strict else "  RESULT: ADVISORY")
        return 1 if args.strict else 0
    print("  RESULT: PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
