"""Spec validation for BackupPolicy resources."""

from dataclasses import dataclass

import kubernetes.client
from croniter import croniter


@dataclass
class ValidationResult:
    valid: bool
    error_type: str = ""
    message: str = ""


def validate_cron(schedule: str) -> ValidationResult:
    """Validate that the schedule is a valid cron expression."""
    if not schedule:
        return ValidationResult(False, "InvalidSchedule", "schedule must not be empty")
    if not croniter.is_valid(schedule):
        return ValidationResult(
            False, "InvalidSchedule", f"invalid cron expression: {schedule!r}"
        )
    return ValidationResult(True)


def validate_pvc(name: str, namespace: str) -> ValidationResult:
    """Check whether the target PVC exists. Returns a warning (not blocking) if missing."""
    if not name:
        return ValidationResult(False, "InvalidTarget", "target PVC name must not be empty")
    try:
        v1 = kubernetes.client.CoreV1Api()
        v1.read_namespaced_persistent_volume_claim(name, namespace)
        return ValidationResult(True)
    except kubernetes.client.ApiException as exc:
        if exc.status == 404:
            return ValidationResult(
                True,  # advisory — PVC may appear later
                "PVCNotFound",
                f"PVC {name!r} not found in namespace {namespace!r} (will retry)",
            )
        return ValidationResult(
            False, "APIError", f"failed to check PVC: {exc.reason}"
        )


def validate_spec(spec: dict, namespace: str) -> list[ValidationResult]:
    """Run all validations and return a list of results (errors and warnings)."""
    results: list[ValidationResult] = []

    results.append(validate_cron(spec.get("schedule", "")))
    results.append(validate_pvc(spec.get("target", ""), namespace))

    retention = spec.get("retention")
    if retention is None or not isinstance(retention, int) or retention < 1:
        results.append(
            ValidationResult(False, "InvalidRetention", "retention must be a positive integer")
        )

    return results
