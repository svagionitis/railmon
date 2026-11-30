"""INI user configuration schema, loader, and 4-tier precedence resolver (G1).

Layer 2 pure-stdlib module with zero upward internal dependencies.
Resolution order (highest to lowest):
    CLI Flag (explicit) > Environment Variable (RAILMON_*) > Config File > Default
"""

import configparser
from dataclasses import asdict, dataclass, field
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Tuple

from railmon.domain.enums import ThemeProfile
from railmon.domain.models import ThresholdConfig

VALID_LOG_LEVELS: FrozenSet[str] = frozenset(
    {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
)
VALID_THEMES: FrozenSet[str] = frozenset(p.value for p in ThemeProfile)
VALID_TILE_PROVIDERS: FrozenSet[str] = frozenset({"carto-dark", "carto-light", "osm"})
VALID_WEBHOOK_FORMATS: FrozenSet[str] = frozenset(
    {"auto", "generic", "telegram", "discord", "slack"}
)

ALLOWED_SCHEMA: Mapping[str, FrozenSet[str]] = {
    "general": frozenset(
        {"db", "reconnect_delay", "retention_days", "log_level", "log_file"}
    ),
    "tui": frozenset({"theme", "fps", "compact", "ascii"}),
    "serve": frozenset({"host", "port", "tile_provider", "cors"}),
    "alerts": frozenset(
        {"webhook_url", "webhook_format", "webhook_chat_id", "webhook_token"}
    ),
    "thresholds": frozenset(
        {
            "delay_careful_min",
            "delay_warning_min",
            "delay_critical_min",
            "stale_careful_sec",
            "stale_warning_sec",
            "stale_critical_sec",
            "overspeed_careful_kmh",
            "overspeed_warning_kmh",
            "overspeed_critical_kmh",
        }
    ),
}

_ENV_MAP: Tuple[Tuple[str, str, str], ...] = (
    ("RAILMON_DB", "db", "str"),
    ("RAILMON_RECONNECT_DELAY", "reconnect_delay", "pos_float"),
    ("RAILMON_RETENTION_DAYS", "retention_days", "opt_pos_int"),
    ("RAILMON_LOG_LEVEL", "log_level", "log_level"),
    ("RAILMON_LOG_FILE", "log_file", "opt_str"),
    ("RAILMON_THEME", "theme", "theme"),
    ("RAILMON_FPS", "fps", "fps"),
    ("RAILMON_COMPACT", "compact", "bool"),
    ("RAILMON_ASCII", "ascii", "bool"),
    ("RAILMON_SERVE_HOST", "host", "str"),
    ("RAILMON_SERVE_PORT", "port", "port"),
    ("RAILMON_TILE_PROVIDER", "tile_provider", "tile_provider"),
    ("RAILMON_SERVE_CORS", "cors", "bool"),
    ("RAILMON_WEBHOOK_URL", "webhook_url", "opt_str"),
    ("RAILMON_WEBHOOK_FORMAT", "webhook_format", "webhook_format"),
    ("RAILMON_WEBHOOK_CHAT_ID", "webhook_chat_id", "opt_str"),
    ("RAILMON_WEBHOOK_TOKEN", "webhook_token", "opt_str"),
)

_SECRET_FIELDS: FrozenSet[str] = frozenset(
    {"webhook_url", "webhook_chat_id", "webhook_token"}
)


class ConfigError(ValueError):
    """Raised when configuration file syntax, keys, or values are invalid."""


@dataclass(frozen=True)
class RailmonConfig:
    """Resolved, validated runtime configuration across CLI, Env, File, and Defaults."""

    # [general]
    db: str = "railway_history.db"
    reconnect_delay: float = 3.0
    retention_days: Optional[int] = None
    log_level: str = "INFO"
    log_file: Optional[str] = None

    # [tui]
    theme: str = "azure"
    fps: float = 15.0
    compact: bool = False
    ascii: bool = False

    # [serve]
    host: str = "127.0.0.1"
    port: int = 8080
    tile_provider: str = "carto-dark"
    cors: bool = False

    # [alerts]
    webhook_url: Optional[str] = None
    webhook_format: str = "auto"
    webhook_chat_id: Optional[str] = None
    webhook_token: Optional[str] = None

    # [thresholds]
    thresholds: ThresholdConfig = field(default_factory=ThresholdConfig)

    # Metadata
    config_file: Optional[str] = None

    def redacted_dict(self) -> Dict[str, Any]:
        """Return a log/diagnostic-safe dictionary with secret fields masked."""
        data: Dict[str, Any] = {
            "config_file": self.config_file,
            "db": self.db,
            "reconnect_delay": self.reconnect_delay,
            "retention_days": self.retention_days,
            "log_level": self.log_level,
            "log_file": self.log_file,
            "theme": self.theme,
            "fps": self.fps,
            "compact": self.compact,
            "ascii": self.ascii,
            "host": self.host,
            "port": self.port,
            "tile_provider": self.tile_provider,
            "cors": self.cors,
            "webhook_url": "***" if self.webhook_url else None,
            "webhook_format": self.webhook_format,
            "webhook_chat_id": "***" if self.webhook_chat_id else None,
            "webhook_token": "***" if self.webhook_token else None,
            "thresholds": asdict(self.thresholds),
        }
        return data


def resolve_default_config_path(
    env: Optional[Mapping[str, str]] = None,
    platform_name: Optional[str] = None,
) -> Path:
    """Resolve platform-standard user configuration file path (XDG / AppData)."""
    environ = env if env is not None else os.environ
    plat = platform_name if platform_name is not None else sys.platform

    if plat == "win32":
        app_data = environ.get("APPDATA", "").strip()
        base = Path(app_data) if app_data else (Path.home() / "AppData" / "Roaming")
        return base / "railmon" / "railmon.conf"

    xdg_home = environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg_home).expanduser() if xdg_home else (Path.home() / ".config")
    return base / "railmon" / "railmon.conf"


def _parse_bool(raw: Any, key: str) -> bool:
    if isinstance(raw, bool):
        return raw
    cleaned = str(raw).strip().lower()
    if cleaned in {"1", "true", "yes", "on"}:
        return True
    if cleaned in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"Invalid boolean value for '{key}': {raw!r}")


def _parse_float(raw: Any, key: str) -> float:
    try:
        return float(raw)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid float value for '{key}': {raw!r}") from exc


def _parse_int(raw: Any, key: str) -> int:
    if isinstance(raw, bool):
        raise ConfigError(f"Invalid integer value for '{key}': {raw!r}")
    try:
        return int(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"Invalid integer value for '{key}': {raw!r}") from exc


_THEME_ALIASES: Mapping[str, str] = {
    "hellenic": "azure",
    "default": "azure",
    "blue": "azure",
    "crt": "amber",
    "vt220": "amber",
    "green": "matrix",
    "solarized_dark": "solarized",
    "mono": "monochrome",
    "bw": "monochrome",
    "white": "light",
    "day": "light",
    "daylight": "light",
    "light_bg": "light",
}


def _parse_str(raw: Any, key: str) -> str:
    val = str(raw).strip()
    if not val:
        raise ConfigError(f"Option '{key}' cannot be empty")
    return val


def _parse_opt_str(raw: Any, _key: str) -> Optional[str]:
    if raw is None:
        return None
    val = str(raw).strip()
    return val if val else None


def _parse_pos_float(raw: Any, key: str) -> float:
    fval = _parse_float(raw, key)
    if fval <= 0.0:
        raise ConfigError(f"Option '{key}' must be > 0, got {fval}")
    return fval


def _parse_nonneg_float(raw: Any, key: str) -> float:
    fval = _parse_float(raw, key)
    if fval < 0.0:
        raise ConfigError(f"Option '{key}' must be >= 0, got {fval}")
    return fval


def _parse_fps(raw: Any, key: str) -> float:
    fval = _parse_float(raw, key)
    if fval < 1.0 or fval > 15.0:
        raise ConfigError(f"Option '{key}' must be between 1.0 and 15.0, got {fval}")
    return fval


def _parse_port(raw: Any, key: str) -> int:
    ival = _parse_int(raw, key)
    if ival < 1 or ival > 65535:
        raise ConfigError(f"Option '{key}' must be between 1 and 65535, got {ival}")
    return ival


def _parse_opt_pos_int(raw: Any, key: str) -> Optional[int]:
    if raw is None or not str(raw).strip():
        return None
    ival = _parse_int(raw, key)
    if ival <= 0:
        raise ConfigError(f"Option '{key}' must be a positive integer (> 0), got {ival}")
    return ival


def _parse_log_level(raw: Any, _key: str) -> str:
    lvl = str(raw).strip().upper()
    if lvl not in VALID_LOG_LEVELS:
        raise ConfigError(f"Invalid log_level '{raw}'; expected one of {sorted(VALID_LOG_LEVELS)}")
    return lvl


def _parse_theme(raw: Any, _key: str) -> str:
    th = str(raw).strip().lower().replace("-", "_")
    resolved = _THEME_ALIASES.get(th, th)
    if resolved not in VALID_THEMES:
        raise ConfigError(f"Unknown theme '{raw}'; expected one of {sorted(VALID_THEMES)}")
    return resolved


def _parse_tile_provider(raw: Any, _key: str) -> str:
    tp = str(raw).strip().lower()
    if tp not in VALID_TILE_PROVIDERS:
        raise ConfigError(
            f"Invalid tile_provider '{raw}'; expected one of {sorted(VALID_TILE_PROVIDERS)}"
        )
    return tp


def _parse_webhook_format(raw: Any, _key: str) -> str:
    wf = str(raw).strip().lower()
    if wf not in VALID_WEBHOOK_FORMATS:
        raise ConfigError(
            f"Invalid webhook_format '{raw}'; expected one of {sorted(VALID_WEBHOOK_FORMATS)}"
        )
    return wf


_TYPE_PARSERS: Mapping[str, Callable[[Any, str], Any]] = {
    "str": _parse_str,
    "opt_str": _parse_opt_str,
    "bool": _parse_bool,
    "pos_float": _parse_pos_float,
    "nonneg_float": _parse_nonneg_float,
    "fps": _parse_fps,
    "port": _parse_port,
    "opt_pos_int": _parse_opt_pos_int,
    "log_level": _parse_log_level,
    "theme": _parse_theme,
    "tile_provider": _parse_tile_provider,
    "webhook_format": _parse_webhook_format,
}


def _parse_typed(kind: str, raw: Any, key: str) -> Any:
    """Validate and coerce a single configuration value by semantic kind."""
    parser_fn = _TYPE_PARSERS.get(kind)
    if parser_fn is None:
        raise ConfigError(f"Unsupported config kind '{kind}' for '{key}'")
    return parser_fn(raw, key)


_KEY_KINDS: Mapping[str, str] = {
    "db": "str",
    "reconnect_delay": "pos_float",
    "retention_days": "opt_pos_int",
    "log_level": "log_level",
    "log_file": "opt_str",
    "theme": "theme",
    "fps": "fps",
    "compact": "bool",
    "ascii": "bool",
    "host": "str",
    "port": "port",
    "tile_provider": "tile_provider",
    "cors": "bool",
    "webhook_url": "opt_str",
    "webhook_format": "webhook_format",
    "webhook_chat_id": "opt_str",
    "webhook_token": "opt_str",
}


def _read_ini_file(path: Path) -> Tuple[Dict[str, Any], Dict[str, float]]:
    """Parse and strictly validate an INI configuration file."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open("r", encoding="utf-8") as fh:
            parser.read_file(fh)
    except OSError as exc:
        raise ConfigError(f"Failed to read configuration file '{path}': {exc}") from exc
    except configparser.Error as exc:
        raise ConfigError(f"Malformed INI syntax in '{path}': {exc}") from exc

    values: Dict[str, Any] = {}
    thresh: Dict[str, float] = {}

    for section in parser.sections():
        allowed_keys = ALLOWED_SCHEMA.get(section)
        if allowed_keys is None:
            raise ConfigError(
                f"Unknown config section '[{section}]' in '{path}'; "
                f"allowed sections: {sorted(ALLOWED_SCHEMA)}"
            )
        for key, raw_val in parser.items(section):
            if key not in allowed_keys:
                raise ConfigError(
                    f"Unknown config key '{key}' in section '[{section}]' of '{path}'"
                )
            if section == "thresholds":
                thresh[key] = _parse_typed("nonneg_float", raw_val, f"thresholds.{key}")
            else:
                values[key] = _parse_typed(_KEY_KINDS[key], raw_val, f"{section}.{key}")

    return values, thresh


def load_config(
    config_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    cli_overrides: Optional[Mapping[str, Any]] = None,
) -> RailmonConfig:
    """Load and merge configuration with strict CLI > Env > File > Default precedence."""
    environ = env if env is not None else os.environ
    explicit_path = config_path if (config_path and config_path.strip()) else None
    if explicit_path is None:
        env_cfg = environ.get("RAILMON_CONFIG", "").strip()
        if env_cfg:
            explicit_path = env_cfg

    loaded_file: Optional[str] = None
    merged: Dict[str, Any] = {}
    thresh_vals: Dict[str, float] = {}

    if explicit_path is not None:
        target = Path(explicit_path).expanduser()
        if not target.is_file():
            raise ConfigError(f"Configuration file not found: {target}")
        merged, thresh_vals = _read_ini_file(target)
        loaded_file = str(target)
    else:
        default_path = resolve_default_config_path(env=environ)
        if default_path.is_file():
            merged, thresh_vals = _read_ini_file(default_path)
            loaded_file = str(default_path)

    # Layer 2: Environment variable overrides (RAILMON_*)
    for env_key, dest_key, kind in _ENV_MAP:
        raw_env = environ.get(env_key)
        if raw_env is not None and raw_env.strip() != "":
            merged[dest_key] = _parse_typed(kind, raw_env, env_key)

    # Layer 1: Explicit CLI overrides (highest priority)
    if cli_overrides:
        for dest_key, cli_val in cli_overrides.items():
            if dest_key not in _KEY_KINDS:
                raise ConfigError(f"Unknown CLI override key: '{dest_key}'")
            merged[dest_key] = _parse_typed(_KEY_KINDS[dest_key], cli_val, dest_key)

    try:
        thresholds = ThresholdConfig(**thresh_vals) if thresh_vals else ThresholdConfig()
    except ValueError as exc:
        raise ConfigError(f"Invalid [thresholds] configuration: {exc}") from exc

    return RailmonConfig(
        db=merged.get("db", "railway_history.db"),
        reconnect_delay=merged.get("reconnect_delay", 3.0),
        retention_days=merged.get("retention_days", None),
        log_level=merged.get("log_level", "INFO"),
        log_file=merged.get("log_file", None),
        theme=merged.get("theme", "azure"),
        fps=merged.get("fps", 15.0),
        compact=merged.get("compact", False),
        ascii=merged.get("ascii", False),
        host=merged.get("host", "127.0.0.1"),
        port=merged.get("port", 8080),
        tile_provider=merged.get("tile_provider", "carto-dark"),
        cors=merged.get("cors", False),
        webhook_url=merged.get("webhook_url", None),
        webhook_format=merged.get("webhook_format", "auto"),
        webhook_chat_id=merged.get("webhook_chat_id", None),
        webhook_token=merged.get("webhook_token", None),
        thresholds=thresholds,
        config_file=loaded_file,
    )
