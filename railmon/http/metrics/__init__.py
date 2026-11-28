"""Embedded zero-dependency Prometheus & OpenMetrics operational exporter package."""

from typing import List

from railmon.domain import _version as _railmon_version

from railmon.http.metrics.collector import (
    BaseCollector,
    MetricRegistry,
    ProcessMetricsCollector,
    StorageMetricsCollector,
    StreamMetricsCollector,
    TrainTelemetryCollector,
    WatchdogMetricsCollector,
)
from railmon.http.metrics.formatter import (
    MetricsFormatter,
    escape_help_string,
    escape_label_value,
    format_float,
    negotiate_metrics_format,
)
from railmon.http.metrics.models import (
    RE_UNIT,
    RESERVED_GAUGE_SUFFIXES,
    ExporterConfig,
    MetricFamily,
    MetricType,
    Sample,
    canonical_family_base_name,
)
from railmon.http.metrics.server import (
    MetricsRequestHandler,
    MetricsServer,
)

__version__: str = _railmon_version.__version__
__author__: str = _railmon_version.__author__

__all__: List[str] = [
    "__version__",
    "__author__",
    "RE_UNIT",
    "RESERVED_GAUGE_SUFFIXES",
    "canonical_family_base_name",
    "MetricType",
    "Sample",
    "MetricFamily",
    "ExporterConfig",
    "MetricsFormatter",
    "escape_help_string",
    "escape_label_value",
    "format_float",
    "negotiate_metrics_format",
    "BaseCollector",
    "MetricRegistry",
    "TrainTelemetryCollector",
    "WatchdogMetricsCollector",
    "StreamMetricsCollector",
    "StorageMetricsCollector",
    "ProcessMetricsCollector",
    "MetricsServer",
    "MetricsRequestHandler",
]
