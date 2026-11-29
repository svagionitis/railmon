"""Zero-dependency deprecation warning helper for v0.x legacy compatibility shims."""

import warnings

__all__ = ["warn_legacy_shim"]


def warn_legacy_shim(
    legacy_name: str,
    canonical_name: str,
    removal_version: str = "1.0.0",
) -> None:
    """Emit a DeprecationWarning directing callers to the canonical railmon.* module."""
    warnings.warn(
        f"Importing '{legacy_name}' is deprecated and will be removed in railmon "
        f"v{removal_version}; import from '{canonical_name}' instead.",
        DeprecationWarning,
        stacklevel=3,
    )
