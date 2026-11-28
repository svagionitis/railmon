"""Backwards-compatible shim re-exporting railmon.storage.schema."""

from railmon.storage.schema import (
    List,
    Optional,
    Tuple,
    logger,
    CURRENT_SCHEMA_VERSION,
    _SET_USER_VERSION_V1_SQL,
    _SET_USER_VERSION_V2_SQL,
    SCHEMA_V1_STATEMENTS,
    SCHEMA_V2_INDEX_STATEMENTS,
    SchemaManager,
    init_db,
)

__all__ = [
    "List",
    "Optional",
    "Tuple",
    "logger",
    "CURRENT_SCHEMA_VERSION",
    "_SET_USER_VERSION_V1_SQL",
    "_SET_USER_VERSION_V2_SQL",
    "SCHEMA_V1_STATEMENTS",
    "SCHEMA_V2_INDEX_STATEMENTS",
    "SchemaManager",
    "init_db",
]
