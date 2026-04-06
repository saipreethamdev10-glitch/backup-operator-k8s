from prometheus_client import Counter, Gauge, Histogram, start_http_server

RECONCILIATION_TOTAL = Counter(
    "backuppolicy_reconciliation_total",
    "Total number of BackupPolicy reconciliations",
    ["name", "namespace", "result"],
)

RECONCILIATION_DURATION = Histogram(
    "backuppolicy_reconciliation_duration_seconds",
    "Time spent reconciling a BackupPolicy",
    ["name", "namespace"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

ACTIVE_COUNT = Gauge(
    "backuppolicy_active_count",
    "Number of non-suspended BackupPolicies",
    ["namespace"],
)

LAST_SUCCESSFUL_BACKUP = Gauge(
    "backuppolicy_last_successful_backup_timestamp",
    "Unix timestamp of the last successful backup",
    ["name", "namespace"],
)

ERRORS_TOTAL = Counter(
    "backuppolicy_errors_total",
    "Total errors encountered during reconciliation",
    ["name", "namespace", "error_type"],
)


def start_metrics_server(port: int = 8080) -> None:
    """Start the Prometheus HTTP metrics server in a daemon thread."""
    start_http_server(port)
