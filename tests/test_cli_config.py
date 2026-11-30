"""Unit and CLI integration tests for G1: User Configuration File (railmon.conf, -C/--config)."""

import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from railmon.cli.main import main
from railmon.cli.parser import build_parser, extract_cli_overrides
from railmon.domain import (
    ConfigError,
    LayoutMode,
    RailmonConfig,
    ThresholdConfig,
    load_config,
    resolve_default_config_path,
)


class TestConfigPathAndDefaults(unittest.TestCase):
    """Verify cross-platform path resolution and missing-file behavior."""

    def test_posix_xdg_config_home(self) -> None:
        p = resolve_default_config_path(
            env={"XDG_CONFIG_HOME": "/tmp/custom_xdg"},
            platform_name="linux",
        )
        self.assertEqual(p, Path("/tmp/custom_xdg") / "railmon" / "railmon.conf")

    def test_posix_fallback_dot_config(self) -> None:
        p = resolve_default_config_path(env={}, platform_name="linux")
        self.assertEqual(p, Path.home() / ".config" / "railmon" / "railmon.conf")

    def test_windows_appdata_path(self) -> None:
        p = resolve_default_config_path(
            env={"APPDATA": r"C:\Users\Test\AppData\Roaming"},
            platform_name="win32",
        )
        self.assertEqual(p, Path(r"C:\Users\Test\AppData\Roaming") / "railmon" / "railmon.conf")

    def test_missing_default_config_falls_back_silently(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = load_config(
                config_path=None,
                env={"XDG_CONFIG_HOME": td, "APPDATA": td},
            )
            self.assertIsNone(cfg.config_file)
            self.assertEqual(cfg.db, "railway_history.db")
            self.assertEqual(cfg.theme, "azure")
            self.assertEqual(cfg.fps, 15.0)
            self.assertFalse(cfg.compact)

    def test_missing_explicit_config_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = str(Path(td) / "does_not_exist.conf")
            with self.assertRaises(ConfigError):
                load_config(config_path=missing, env={})


class TestConfigPrecedenceAndValidation(unittest.TestCase):
    """Verify 4-tier CLI > Env > File > Default precedence and strict validation."""

    def test_four_tier_precedence_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conf_path = Path(td) / "railmon.conf"
            conf_path.write_text(
                (
                    "[general]\n"
                    "db = file.db\n"
                    "reconnect_delay = 7.5\n"
                    "retention_days = 14\n"
                    "log_level = WARNING\n\n"
                    "[tui]\n"
                    "theme = light\n"
                    "fps = 8.0\n"
                    "compact = true\n\n"
                    "[serve]\n"
                    "host = 0.0.0.0\n"
                    "port = 9090\n"
                    "tile_provider = osm\n"
                    "cors = true\n\n"
                    "[alerts]\n"
                    "webhook_url = https://hooks.example.test/secret\n"
                    "webhook_format = slack\n"
                    "webhook_chat_id = 123456\n"
                    "webhook_token = tok_secret_xyz\n\n"
                    "[thresholds]\n"
                    "delay_careful_min = 2.0\n"
                    "delay_warning_min = 6.0\n"
                    "delay_critical_min = 12.0\n"
                ),
                encoding="utf-8",
            )

            # File overrides Default; Env overrides File; CLI overrides Env
            cfg = load_config(
                config_path=str(conf_path),
                env={
                    "RAILMON_THEME": "amber",
                    "RAILMON_FPS": "10.0",
                    "RAILMON_DB": "env.db",
                },
                cli_overrides={"theme": "matrix", "fps": 15.0},
            )
            self.assertEqual(cfg.theme, "matrix")  # CLI wins over Env & File
            self.assertEqual(cfg.fps, 15.0)  # CLI matching default still wins over Env & File
            self.assertEqual(cfg.db, "env.db")  # Env wins over File
            self.assertEqual(cfg.reconnect_delay, 7.5)  # File wins over Default
            self.assertEqual(cfg.retention_days, 14)
            self.assertEqual(cfg.log_level, "WARNING")
            self.assertTrue(cfg.compact)
            self.assertEqual(cfg.host, "0.0.0.0")
            self.assertEqual(cfg.port, 9090)
            self.assertEqual(cfg.tile_provider, "osm")
            self.assertTrue(cfg.cors)
            self.assertEqual(cfg.thresholds.delay_careful_min, 2.0)
            self.assertEqual(cfg.thresholds.delay_warning_min, 6.0)
            self.assertEqual(cfg.thresholds.delay_critical_min, 12.0)

            # Secret redaction
            redacted = cfg.redacted_dict()
            self.assertEqual(redacted["webhook_url"], "***")
            self.assertEqual(redacted["webhook_token"], "***")
            self.assertEqual(redacted["webhook_chat_id"], "***")
            self.assertNotIn("secret", str(redacted))

    def test_rejects_unknown_section_and_unknown_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_sec = Path(td) / "bad_sec.conf"
            bad_sec.write_text("[unknown_section]\nfoo = bar\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_sec), env={})

            bad_key = Path(td) / "bad_key.conf"
            bad_key.write_text("[tui]\nbogus_key = 123\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_key), env={})

    def test_rejects_malformed_ini_and_invalid_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            malformed = Path(td) / "bad.conf"
            malformed.write_text("not_a_section_header\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(malformed), env={})

            bad_fps = Path(td) / "fps.conf"
            bad_fps.write_text("[tui]\nfps = 0\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_fps), env={})

            bad_port = Path(td) / "port.conf"
            bad_port.write_text("[serve]\nport = 70000\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_port), env={})

            bad_theme = Path(td) / "theme.conf"
            bad_theme.write_text("[tui]\ntheme = neon_pink\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_theme), env={})

            bad_thresh = Path(td) / "thresh.conf"
            bad_thresh.write_text(
                "[thresholds]\ndelay_careful_min = 15\ndelay_warning_min = 5\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                load_config(config_path=str(bad_thresh), env={})


class TestCLIConfigIntegration(unittest.TestCase):
    """Verify -C/--config CLI parsing, explicit override extraction, and main() dispatch."""

    def test_extract_cli_overrides_only_includes_explicit_flags(self) -> None:
        parser = build_parser()
        argv = ["--tui", "--fps=12.0", "--theme", "light"]
        args = parser.parse_args(argv)
        overrides = extract_cli_overrides(args, argv)
        self.assertEqual(overrides, {"fps": 12.0, "theme": "light"})
        self.assertNotIn("db", overrides)
        self.assertNotIn("compact", overrides)

    def test_main_exits_2_on_missing_explicit_config(self) -> None:
        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            rc = main(["-C", "nonexistent_railmon_test_12345.conf", "--tui"])
        self.assertEqual(rc, 2)
        self.assertIn("Configuration file not found", stderr_buf.getvalue())

    def test_main_applies_config_file_to_tui_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conf_path = Path(td) / "railmon.conf"
            conf_path.write_text(
                (
                    "[tui]\n"
                    "theme = light\n"
                    "fps = 9.0\n"
                    "compact = true\n\n"
                    "[thresholds]\n"
                    "delay_careful_min = 2.0\n"
                    "delay_warning_min = 8.0\n"
                    "delay_critical_min = 16.0\n"
                ),
                encoding="utf-8",
            )
            mock_tui = MagicMock()
            with patch("railmon.cli.main.run_tui_mode", mock_tui), patch.dict(
                "os.environ", {}, clear=True
            ):
                rc = main(["-C", str(conf_path), "--tui", "--demo"])
            self.assertEqual(rc, 0)
            mock_tui.assert_called_once()
            kwargs = mock_tui.call_args.kwargs
            self.assertEqual(kwargs["theme"], "light")
            self.assertEqual(kwargs["fps"], 9.0)
            self.assertEqual(kwargs["layout_mode"], LayoutMode.COMPACT_ROSTER)
            self.assertEqual(
                kwargs["thresholds"],
                ThresholdConfig(
                    delay_careful_min=2.0,
                    delay_warning_min=8.0,
                    delay_critical_min=16.0,
                ),
            )


if __name__ == "__main__":
    unittest.main()
