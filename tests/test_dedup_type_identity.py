"""Regression tests for P1-15 (H-1): single runtime type identity and deduplication."""

import json
from pathlib import Path
import tempfile
import unittest

import railmon.cli.commands.core as cli_core
import railmon.cli.formatters.tables as cli_tables
import railmon.domain as domain
import railmon.domain.enums as domain_enums
import railmon.domain.timezone as domain_tz
import railmon.http.web.daemon as web_daemon
import railmon.ingestion.cab_launcher as cab_launcher
import railmon.safety as safety
import railmon.topology as topology
import railmon.topology.station_names as station_names
import railmon.tui.mock_engine as mock_engine
import railmon.tui.theme as tui_theme


class TestDedupTypeIdentity(unittest.TestCase):
    """Verify H-1 deduplication preserves single runtime class/function identity."""

    def test_topology_and_mock_engine_share_exact_types(self) -> None:
        """StationNode, TrackPolyline, and GIS helpers must be identical objects."""
        self.assertIs(mock_engine.StationNode, topology.StationNode)
        self.assertIs(mock_engine.TrackPolyline, topology.TrackPolyline)
        self.assertIs(mock_engine.haversine_distance, topology.haversine_distance)
        self.assertIs(mock_engine.calculate_bearing, topology.calculate_bearing)
        self.assertIs(mock_engine.project_point_to_segment, topology.project_point_to_segment)
        self.assertIs(mock_engine.snap_to_track_network, topology.snap_to_track_network)
        self.assertIs(mock_engine.normalize_station_key, topology.normalize_station_key)
        self.assertIs(mock_engine.build_station_index, topology.build_station_index)
        self.assertIs(mock_engine.load_stations, topology.load_stations)
        self.assertIs(mock_engine.load_tracks, topology.load_tracks)
        self.assertIs(mock_engine.load_infrastructure, topology.load_infrastructure)
        self.assertIs(mock_engine.resolve_station_for_cli, topology.resolve_station_for_cli)

    def test_safety_loaders_shared_and_filter_active_slow_orders(self) -> None:
        """load_speed_limits/load_slow_orders are canonical and filter active TSRs."""
        self.assertIs(mock_engine.load_speed_limits, safety.load_speed_limits)
        self.assertIs(mock_engine.load_slow_orders, safety.load_slow_orders)

        payload = {
            "corridors": [],
            "slow_orders": [
                {
                    "id": "tsr-active",
                    "corridor_id": "pathe-mainline",
                    "name": "Active TSR",
                    "max_speed_kmh": 40.0,
                    "active": True,
                    "points": [[38.0, 23.7], [38.01, 23.71]],
                },
                {
                    "id": "tsr-inactive",
                    "corridor_id": "pathe-mainline",
                    "name": "Inactive TSR",
                    "max_speed_kmh": 50.0,
                    "active": False,
                    "points": [[38.02, 23.72], [38.03, 23.73]],
                },
            ],
        }
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", encoding="utf-8", delete=False
        ) as tmp:
            json.dump(payload, tmp)
            tmp_path = Path(tmp.name)

        try:
            active_orders = safety.load_slow_orders(str(tmp_path))
            self.assertEqual([o.id for o in active_orders], ["tsr-active"])
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_canonical_load_tracks_parses_corridors_schema(self) -> None:
        """railmon.topology.load_tracks() must load real corridors from tracks.json."""
        tracks = topology.load_tracks()
        self.assertIn("pathe-mainline", tracks)
        self.assertIsInstance(tracks["pathe-mainline"], topology.TrackPolyline)
        self.assertGreater(tracks["pathe-mainline"].total_length_m, 100000.0)

    def test_cross_module_helpers_are_single_source_of_truth(self) -> None:
        """Timetable formatters, theme cycling, and TTY detection share canonical defs."""
        self.assertIs(cli_tables.format_timetable_time, station_names.format_timetable_time)
        self.assertIs(
            cli_tables.resolve_timetable_station_name,
            station_names.resolve_timetable_station_name,
        )
        self.assertIs(tui_theme.get_next_theme, domain_enums.get_next_theme)
        self.assertIs(cli_core.is_tty_supported, domain.is_tty_supported)

        with self.assertRaises(TypeError):
            domain_enums.get_next_theme("amber")  # type: ignore[arg-type]

    def test_disambiguated_helpers_preserve_compat_aliases(self) -> None:
        """Disambiguated cab validator and web signal handler keep compat aliases."""
        self.assertIs(
            cab_launcher.sanitize_train_identifier,
            cab_launcher.validate_cab_train_identifier,
        )
        self.assertIs(
            web_daemon.install_signal_handlers,
            web_daemon.install_web_signal_handlers,
        )

    def test_renderer_imports_canonical_types_and_timezone(self) -> None:
        """Renderer uses canonical StationNode, TrackPolyline, and ATHENS_TZ."""
        try:
            import railmon.tui.renderer as renderer
        except ImportError:
            self.skipTest("curses not available in this environment")

        self.assertIs(renderer.StationNode, topology.StationNode)
        self.assertIs(renderer.TrackPolyline, topology.TrackPolyline)
        self.assertIs(renderer._ATHENS_TZ, domain_tz.ATHENS_TZ)
        self.assertEqual(renderer.PAIR_DEFAULT, tui_theme.PAIR_DEFAULT)
        self.assertEqual(renderer.PAIR_CONNECTED, tui_theme.PAIR_CONNECTED)


if __name__ == "__main__":
    unittest.main()
