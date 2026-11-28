#!/usr/bin/env python3
"""Zero-dependency AST architectural governance verifier for railmon.

Enforces the 4-layer acyclic package boundaries defined in Phase 3 (P2-6):
  1. Zero circular imports across all railmon.* modules (including lazy imports).
  2. Strict layer boundary matrix (no upward imports, no curses in headless layers,
     railmon.domain and railmon.http.base have 0 internal railmon.* dependencies,
     railmon.storage never imports railmon.tui).
  3. Zero runtime monkey-patching of store methods (update_positions, etc.).
  4. Zero undefined globals via symtable across all railmon/ production modules.
"""

import argparse
import ast
import builtins
from dataclasses import dataclass
from pathlib import Path
import symtable
import sys
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
RAILMON_ROOT = REPO_ROOT / "railmon"

_CURSES_MODULES: FrozenSet[str] = frozenset({"curses", "_curses"})
_FORBIDDEN_MONKEY_PATCH_ATTRS: FrozenSet[str] = frozenset(
    {
        "update_positions",
        "ingest_replay_observations",
        "replace_replay_state",
    }
)
_LEGACY_TOP_LEVEL: FrozenSet[str] = frozenset(
    {
        "train_tracker",
        "tui",
        "storage",
        "server",
        "exporter",
        "gtfs_rt",
        "railmon_http",
        "railmon_watchdog",
    }
)

# Map subsystem prefix -> allowed internal railmon.<subpkg> prefixes
_ALLOWED_INTERNAL_DEPS: Dict[str, FrozenSet[str]] = {
    "railmon.domain": frozenset({"railmon.domain"}),
    "railmon.topology": frozenset({"railmon.domain", "railmon.topology"}),
    "railmon.safety": frozenset({"railmon.domain", "railmon.topology", "railmon.safety"}),
    "railmon.storage": frozenset({"railmon.domain", "railmon.storage"}),
    "railmon.store": frozenset(
        {"railmon.domain", "railmon.topology", "railmon.safety", "railmon.store"}
    ),
    "railmon.ingestion": frozenset(
        {"railmon.domain", "railmon.store", "railmon.storage", "railmon.ingestion"}
    ),
    "railmon.alerts": frozenset({"railmon.domain", "railmon.topology", "railmon.alerts"}),
    "railmon.http.base": frozenset(),
    "railmon.http": frozenset(
        {
            "railmon.domain",
            "railmon.topology",
            "railmon.safety",
            "railmon.store",
            "railmon.storage",
            "railmon.http",
        }
    ),
    "railmon.tui": frozenset(
        {
            "railmon.domain",
            "railmon.topology",
            "railmon.safety",
            "railmon.store",
            "railmon.storage",
            "railmon.ingestion",
            "railmon.alerts",
            "railmon.tui",
        }
    ),
    "railmon.cli": frozenset(
        {
            "railmon.domain",
            "railmon.topology",
            "railmon.safety",
            "railmon.store",
            "railmon.storage",
            "railmon.ingestion",
            "railmon.alerts",
            "railmon.http",
            "railmon.tui",
            "railmon.cli",
        }
    ),
}

_HEADLESS_SUBSYSTEMS: FrozenSet[str] = frozenset(
    {
        "railmon.domain",
        "railmon.topology",
        "railmon.safety",
        "railmon.storage",
        "railmon.store",
        "railmon.ingestion",
        "railmon.alerts",
        "railmon.http.base",
        "railmon.http",
    }
)


@dataclass(frozen=True)
class ArchitectureViolation:
    """Represents a single architectural governance violation."""

    rule_id: str
    filepath: str
    line: int
    message: str


def _module_name_for_path(py_path: Path, root: Path = REPO_ROOT) -> str:
    """Convert a Python file path to its dotted module name."""
    rel = py_path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _subsystem_for_module(mod_name: str) -> str:
    """Map a dotted railmon.* module name to its architectural subsystem key."""
    if mod_name == "railmon.http.base":
        return "railmon.http.base"
    parts = mod_name.split(".")
    if len(parts) >= 2:
        return f"{parts[0]}.{parts[1]}"
    return mod_name


def _extract_imports(tree: ast.AST) -> List[Tuple[int, str]]:
    """Return list of (lineno, imported_module_name) across top-level and lazy imports."""
    imports: List[Tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append((node.lineno, node.module))
    return imports


def _find_import_cycles(graph: Dict[str, Set[str]]) -> List[List[str]]:
    """Detect directed import cycles using iterative DFS (PY-MISRA-10 recursion-free)."""
    visited: Set[str] = set()
    cycles: List[List[str]] = []

    for start in sorted(graph.keys()):
        if start in visited:
            continue
        stack: List[Tuple[str, List[str]]] = [(start, sorted(graph.get(start, set())))]
        path: List[str] = [start]
        on_path: Set[str] = {start}
        visited.add(start)

        while stack:
            current, neighbors = stack[-1]
            if not neighbors:
                stack.pop()
                path.pop()
                on_path.discard(current)
                continue
            nxt = neighbors.pop(0)
            if nxt in on_path:
                idx = path.index(nxt)
                cycles.append(path[idx:] + [nxt])
            elif nxt not in visited and nxt in graph:
                visited.add(nxt)
                path.append(nxt)
                on_path.add(nxt)
                stack.append((nxt, sorted(graph.get(nxt, set()))))

    return cycles


def _check_undefined_globals(src: str, filepath: str) -> List[ArchitectureViolation]:
    """Check for undefined global symbol references using stdlib symtable (iterative)."""
    violations: List[ArchitectureViolation] = []
    builtin_names = set(dir(builtins)) | {"__file__", "__name__", "__package__", "__all__", "__doc__"}
    top = symtable.symtable(src, filepath, "exec")
    defined_top: Set[str] = {
        sym.get_name()
        for sym in top.get_symbols()
        if sym.is_assigned() or sym.is_imported() or sym.is_namespace()
    }

    stack: List[symtable.SymbolTable] = [top]
    seen_undef: Set[str] = set()
    while stack:
        tbl = stack.pop()
        for sym in tbl.get_symbols():
            name = sym.get_name()
            if (
                sym.is_global()
                and not sym.is_assigned()
                and not sym.is_imported()
                and name not in builtin_names
                and name not in defined_top
                and name not in seen_undef
            ):
                seen_undef.add(name)
                violations.append(
                    ArchitectureViolation(
                        rule_id="ARCH-04",
                        filepath=filepath,
                        line=1,
                        message=f"Undefined global symbol '{name}'",
                    )
                )
        stack.extend(tbl.get_children())

    return violations


def check_architecture(railmon_dir: Path = RAILMON_ROOT) -> List[ArchitectureViolation]:
    """Run all architectural governance checks over railmon/."""
    violations: List[ArchitectureViolation] = []
    py_files = sorted(railmon_dir.rglob("*.py"))

    subsystem_graph: Dict[str, Set[str]] = {}

    for py_file in py_files:
        rel_str = py_file.relative_to(REPO_ROOT).as_posix()
        mod_name = _module_name_for_path(py_file, REPO_ROOT)
        subsys = _subsystem_for_module(mod_name)
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel_str)

        # 1. Check layer boundary & legacy-import isolation
        if subsys in _ALLOWED_INTERNAL_DEPS:
            allowed_internal = _ALLOWED_INTERNAL_DEPS[subsys]
            subsystem_graph.setdefault(subsys, set())
            for lineno, imp in _extract_imports(tree):
                root_pkg = imp.split(".")[0]
                if root_pkg in _LEGACY_TOP_LEVEL:
                    violations.append(
                        ArchitectureViolation(
                            rule_id="ARCH-02",
                            filepath=rel_str,
                            line=lineno,
                            message=f"railmon/ module must not import legacy shim '{imp}'",
                        )
                    )
                if subsys in _HEADLESS_SUBSYSTEMS and root_pkg in _CURSES_MODULES:
                    violations.append(
                        ArchitectureViolation(
                            rule_id="ARCH-02",
                            filepath=rel_str,
                            line=lineno,
                            message=f"Headless subsystem '{subsys}' must not import '{imp}'",
                        )
                    )
                if imp.startswith("railmon."):
                    target_subsys = _subsystem_for_module(imp)
                    if target_subsys == "railmon.http.base":
                        check_key = "railmon.http" if subsys != "railmon.http.base" else "railmon.http.base"
                    else:
                        check_key = target_subsys
                    if subsys == "railmon.http.base":
                        violations.append(
                            ArchitectureViolation(
                                rule_id="ARCH-02",
                                filepath=rel_str,
                                line=lineno,
                                message=f"Leaf module railmon.http.base must not import '{imp}'",
                            )
                        )
                    elif check_key not in allowed_internal:
                        violations.append(
                            ArchitectureViolation(
                                rule_id="ARCH-02",
                                filepath=rel_str,
                                line=lineno,
                                message=f"Layer violation: '{subsys}' cannot import '{target_subsys}' ('{imp}')",
                            )
                        )
                    elif target_subsys != subsys and target_subsys != "railmon.http.base":
                        subsystem_graph[subsys].add(target_subsys)

        # 2. Check zero runtime store monkey-patching
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr in _FORBIDDEN_MONKEY_PATCH_ATTRS
                    ):
                        violations.append(
                            ArchitectureViolation(
                                rule_id="ARCH-03",
                                filepath=rel_str,
                                line=node.lineno,
                                message=f"Runtime monkey-patching of '.{target.attr}' is prohibited; use TelemetryListener",
                            )
                        )

        # 3. Check undefined globals via symtable
        violations.extend(_check_undefined_globals(src, rel_str))

    # 4. Check zero subsystem cycles
    for cycle in _find_import_cycles(subsystem_graph):
        violations.append(
            ArchitectureViolation(
                rule_id="ARCH-01",
                filepath="railmon/",
                line=1,
                message="Circular subsystem dependency detected: " + " -> ".join(cycle),
            )
        )

    return violations


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for AST architectural governance checks."""
    parser = argparse.ArgumentParser(description="Verify railmon 4-layer acyclic architecture.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on any architectural violation.",
    )
    args = parser.parse_args(argv)

    violations = check_architecture(RAILMON_ROOT)
    print("=" * 78)
    print("  RAILMON ARCHITECTURAL GOVERNANCE GATE (4-LAYER ACYCLIC AST VERIFIER)")
    print("=" * 78)
    print(f"  Violations : {len(violations)}")
    for v in violations:
        print(f"  [{v.rule_id}] {v.filepath}:{v.line} - {v.message}")
    print("-" * 78)
    if violations:
        print("  RESULT: FAILED" if args.strict else "  RESULT: ADVISORY")
        return 1 if args.strict else 0
    print("  RESULT: PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
