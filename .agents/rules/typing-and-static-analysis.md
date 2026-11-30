---
trigger: glob
globs: "**/*.py, **/pyproject.toml"
---

# Typing, Static Analysis & MyPy Ratchet Standards

This rule establishes strict static typing discipline across `railmon/` so type annotations act as executable architectural contracts.

## 1. Protocols & Composition Over Untyped Mixins
- Prefer `typing.Protocol` interfaces and explicit composition (`self.analytics`, `self.exporters`, `self.archiver`) over untyped multiple-inheritance mixins that implicitly access attributes on `self`.
- If a mixin is retained for backwards compatibility, annotate `self` via a `Protocol` or declare the required attributes explicitly so `mypy --strict` verifies every method.

## 2. Precise Type Modeling
- **Read-Only Parameter Types:** Accept `Sequence[T]` and `Mapping[K, V]` rather than concrete `List[T]` or `Dict[K, V]` when functions do not mutate caller-owned collections.
- **Immutability & Constants:** Mark module-level constants with `Final` where appropriate; use `Literal[...]` or `Enum` for constrained string/mode arguments; use `TypedDict` or frozen `@dataclass(frozen=True)` for structured payloads instead of `Dict[str, Any]`.
- **Minimize `Any`:** Treat `Any` as a boundary type only (e.g., raw `json.loads()` output immediately validated in `from_dict()`). Do not let `Any` leak into domain, topology, safety, or store APIs.

## 3. Targeted `# type: ignore` Discipline
- Bare `# type: ignore` comments are prohibited.
- Every suppression must specify the exact MyPy error code and a concise justification:
  ```python
  value = raw_call()  # type: ignore[no-any-return]  # curses C-API lacks stub
  ```

## 4. PEP 561 Packaging & `mypy --strict` Ratchet
- Ship a `railmon/py.typed` marker file inside the package wheel so downstream consumers can type-check against `railmon`.
- Every new module under `railmon/` must pass `mypy --strict` cleanly on creation.
- Existing subsystems should be ratcheted into `.github/workflows/ci.yml` (`mypy --strict`) package by package without regressing already-strict packages (`railmon/domain`, `scripts/check_architecture.py`).
