"""CronJob manifest builder for BackupPolicy resources."""

MANAGED_BY_LABEL = "backuppolicy-operator"
POLICY_LABEL_KEY = "ops.example.com/backuppolicy"


def cronjob_name(policy_name: str) -> str:
    """Deterministic CronJob name derived from the BackupPolicy name."""
    return f"backup-{policy_name}"


def _build_backup_command(target: str, retention: int) -> str:
    """Build the shell command that simulates backup + retention cleanup."""
    return (
        # -- Backup phase --
        f'echo "========================================" && '
        f'echo "  BACKUP JOB" && '
        f'echo "  PVC:       {target}" && '
        f'echo "  Retention: {retention}" && '
        f'echo "  Timestamp: $(date -u +%Y-%m-%dT%H:%M:%SZ)" && '
        f'echo "  Pod:       $(hostname)" && '
        f'echo "========================================" && '
        f'echo "Simulating backup..." && sleep 5 && '
        f'BACKUP_ID="backup-$(date -u +%Y%m%dT%H%M%SZ)" && '
        f'echo "Backup ${{BACKUP_ID}} complete at $(date -u +%Y-%m-%dT%H:%M:%SZ)" && '
        f'echo "" && '
        # -- Retention cleanup phase --
        f'echo "========================================" && '
        f'echo "  RETENTION CLEANUP" && '
        f'echo "========================================" && '
        f'TOTAL=$(( $(shuf -i {retention}-{retention + 2} -n 1 2>/dev/null || echo {retention + 1}) )) && '
        f'echo "Current backup count: ${{TOTAL}} (retention limit: {retention})" && '
        f'if [ "${{TOTAL}}" -gt {retention} ]; then '
        f'  EXCESS=$(( ${{TOTAL}} - {retention} )) && '
        f'  echo "Scanning old backups for PVC {target}..." && sleep 2 && '
        f'  i=1 && while [ "${{i}}" -le "${{EXCESS}}" ]; do '
        f'    echo "  Deleting backup-old-${{i}} ... done" && '
        f'    i=$(( ${{i}} + 1 )); '
        f'  done && '
        f'  echo "Cleanup complete. {retention} backups retained."; '
        f'else '
        f'  echo "All backups within retention policy. No cleanup needed."; '
        f'fi'
    )


def build_cronjob(
    policy_name: str,
    policy_uid: str,
    namespace: str,
    schedule: str,
    target: str,
    retention: int,
    suspend: bool,
) -> dict:
    """Build a CronJob manifest owned by the given BackupPolicy."""
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {
            "name": cronjob_name(policy_name),
            "namespace": namespace,
            "labels": {
                "app.kubernetes.io/managed-by": MANAGED_BY_LABEL,
                POLICY_LABEL_KEY: policy_name,
            },
            "ownerReferences": [
                {
                    "apiVersion": "ops.example.com/v1alpha1",
                    "kind": "BackupPolicy",
                    "name": policy_name,
                    "uid": policy_uid,
                    "blockOwnerDeletion": True,
                    "controller": True,
                }
            ],
        },
        "spec": {
            "schedule": schedule,
            "suspend": suspend,
            "successfulJobsHistoryLimit": retention,
            "failedJobsHistoryLimit": 1,
            "concurrencyPolicy": "Forbid",
            "jobTemplate": {
                "metadata": {
                    "labels": {
                        "app.kubernetes.io/managed-by": MANAGED_BY_LABEL,
                        POLICY_LABEL_KEY: policy_name,
                    },
                },
                "spec": {
                    "backoffLimit": 2,
                    "template": {
                        "spec": {
                            "restartPolicy": "OnFailure",
                            "containers": [
                                {
                                    "name": "backup",
                                    "image": "busybox:1.36",
                                    "command": [
                                        "/bin/sh",
                                        "-c",
                                        _build_backup_command(target, retention),
                                    ],
                                    "resources": {
                                        "requests": {"cpu": "50m", "memory": "32Mi"},
                                        "limits": {"cpu": "100m", "memory": "64Mi"},
                                    },
                                }
                            ],
                        }
                    },
                },
            },
        },
    }
