"""Helpers for building BackupPolicy status patches."""

import datetime


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def make_condition(
    cond_type: str,
    status: str,
    reason: str = "",
    message: str = "",
) -> dict:
    return {
        "type": cond_type,
        "status": status,
        "reason": reason,
        "message": message,
        "lastTransitionTime": _now_iso(),
    }


def build_ready_status(generation: int) -> dict:
    """Status patch for a successfully reconciled BackupPolicy."""
    return {
        "observedGeneration": generation,
        "conditions": [make_condition("Ready", "True", "Reconciled", "CronJob is in sync")],
    }


def build_error_status(generation: int, reason: str, message: str) -> dict:
    """Status patch when reconciliation encounters a blocking error."""
    return {
        "observedGeneration": generation,
        "conditions": [
            make_condition("Ready", "False", reason, message),
            make_condition("Error", "True", reason, message),
        ],
    }


def build_warning_status(generation: int, warnings: list[str]) -> dict:
    """Status patch for a successful reconciliation with non-blocking warnings."""
    conditions = [
        make_condition("Ready", "True", "ReconciledWithWarnings", "; ".join(warnings))
    ]
    return {
        "observedGeneration": generation,
        "conditions": conditions,
    }
