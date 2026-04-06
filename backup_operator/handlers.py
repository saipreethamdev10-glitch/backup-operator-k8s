"""Kopf handlers for the BackupPolicy operator."""

import logging
import time

import kopf
import kubernetes.client
import kubernetes.config

from backup_operator.cronjob import build_cronjob, cronjob_name
from backup_operator.metrics import (
    ACTIVE_COUNT,
    ERRORS_TOTAL,
    LAST_SUCCESSFUL_BACKUP,
    RECONCILIATION_DURATION,
    RECONCILIATION_TOTAL,
    start_metrics_server,
)
from backup_operator.status import build_ready_status, build_warning_status
from backup_operator.validation import validate_spec

GROUP = "ops.example.com"
VERSION = "v1alpha1"
PLURAL = "backuppolicies"



@kopf.on.startup()
def on_startup(settings: kopf.OperatorSettings, **_):
    try:
        kubernetes.config.load_incluster_config()
    except kubernetes.config.ConfigException:
        kubernetes.config.load_kube_config()

    settings.posting.level = logging.WARNING
    start_metrics_server(port=8080)



def _reconcile(spec: dict, name: str, uid: str, namespace: str, generation: int, logger) -> dict:
    """Core reconciliation logic shared by create, update, and resume."""
    start = time.monotonic()
    result_label = "success"

    try:
        results = validate_spec(spec, namespace)
        errors = [r for r in results if not r.valid]
        warnings = [r.message for r in results if r.valid and r.message]

        if errors:
            err = errors[0]
            ERRORS_TOTAL.labels(name=name, namespace=namespace, error_type=err.error_type).inc()
            raise kopf.PermanentError(f"[{err.error_type}] {err.message}")

        desired = build_cronjob(
            policy_name=name,
            policy_uid=uid,
            namespace=namespace,
            schedule=spec["schedule"],
            target=spec["target"],
            retention=spec["retention"],
            suspend=spec.get("suspend", False),
        )

        batch_v1 = kubernetes.client.BatchV1Api()
        cj_name = cronjob_name(name)

        try:
            batch_v1.read_namespaced_cron_job(cj_name, namespace)
            batch_v1.patch_namespaced_cron_job(cj_name, namespace, {"spec": desired["spec"]})
            logger.info("Updated CronJob %s/%s", namespace, cj_name)
        except kubernetes.client.ApiException as exc:
            if exc.status == 404:
                batch_v1.create_namespaced_cron_job(namespace, desired)
                logger.info("Created CronJob %s/%s", namespace, cj_name)
            else:
                raise

        if not spec.get("suspend", False):
            ACTIVE_COUNT.labels(namespace=namespace).inc(0)  # ensure label exists

        if warnings:
            for w in warnings:
                logger.warning(w)
            return build_warning_status(generation, warnings)

        return build_ready_status(generation)

    except kopf.PermanentError:
        result_label = "permanent_error"
        raise
    except Exception:
        result_label = "error"
        raise
    finally:
        elapsed = time.monotonic() - start
        RECONCILIATION_TOTAL.labels(name=name, namespace=namespace, result=result_label).inc()
        RECONCILIATION_DURATION.labels(name=name, namespace=namespace).observe(elapsed)


def _patch_status(name: str, namespace: str, status_body: dict):
    """Patch the status subresource of a BackupPolicy."""
    api = kubernetes.client.CustomObjectsApi()
    api.patch_namespaced_custom_object_status(
        GROUP, VERSION, namespace, PLURAL, name, body={"status": status_body}
    )



@kopf.on.create(GROUP, VERSION, PLURAL)
def on_create(spec, name, uid, namespace, meta, logger, **_):
    generation = meta.get("generation", 0)
    status_body = _reconcile(spec, name, uid, namespace, generation, logger)
    _patch_status(name, namespace, status_body)
    logger.info("BackupPolicy %s/%s created and reconciled", namespace, name)


@kopf.on.update(GROUP, VERSION, PLURAL, field="spec")
def on_update(spec, name, uid, namespace, meta, logger, **_):
    generation = meta.get("generation", 0)
    status_body = _reconcile(spec, name, uid, namespace, generation, logger)
    _patch_status(name, namespace, status_body)
    logger.info("BackupPolicy %s/%s updated and reconciled", namespace, name)


@kopf.on.resume(GROUP, VERSION, PLURAL)
def on_resume(spec, name, uid, namespace, meta, logger, **_):
    generation = meta.get("generation", 0)
    status_body = _reconcile(spec, name, uid, namespace, generation, logger)
    _patch_status(name, namespace, status_body)
    logger.info("BackupPolicy %s/%s resumed and reconciled", namespace, name)


@kopf.on.delete(GROUP, VERSION, PLURAL, optional=True)
def on_delete(name, namespace, logger, **_):
    # CronJob is garbage-collected via ownerReferences; just log and clean up metrics
    ACTIVE_COUNT.labels(namespace=namespace).dec(0)
    logger.info(
        "BackupPolicy %s/%s deleted — CronJob will be garbage collected", namespace, name
    )



@kopf.timer(GROUP, VERSION, PLURAL, interval=60, sharp=True)
def refresh_status(spec, name, namespace, meta, logger, **_):
    """Periodically check CronJob/Job state and update status fields."""
    batch_v1 = kubernetes.client.BatchV1Api()
    cj_name = cronjob_name(name)

    try:
        cj = batch_v1.read_namespaced_cron_job_status(cj_name, namespace)
    except kubernetes.client.ApiException as exc:
        if exc.status == 404:
            logger.warning("CronJob %s/%s not found during refresh", namespace, cj_name)
            return
        raise

    status_patch: dict = {}

    if cj.status.last_schedule_time:
        status_patch["lastScheduleTime"] = cj.status.last_schedule_time.isoformat()

    if cj.status.last_successful_time:
        ts = cj.status.last_successful_time
        status_patch["lastSuccessfulBackupTime"] = ts.isoformat()
        LAST_SUCCESSFUL_BACKUP.labels(name=name, namespace=namespace).set(ts.timestamp())

    active = cj.status.active or []
    status_patch["activeJobs"] = [
        {"name": ref.name, "startTime": None} for ref in active
    ]

    if status_patch:
        _patch_status(name, namespace, status_patch)
