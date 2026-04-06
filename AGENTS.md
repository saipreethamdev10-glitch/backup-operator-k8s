# BackupPolicy Kubernetes Operator

## Project Overview

A minimal, production-aware Kubernetes Operator built with [Kopf](https://kopf.dev/) (Python) that manages `BackupPolicy` custom resources. Each BackupPolicy reconciles into a Kubernetes CronJob that simulates periodic backups of PersistentVolumeClaims.

## Tech Stack

- **Framework**: Kopf v1 (Python 3.12+)
- **CRD**: `BackupPolicy` at `ops.example.com/v1alpha1`
- **Dependencies**: `kopf`, `kubernetes`, `croniter`, `prometheus_client`

## Project Structure

```
k8s-operator/
  manifests/              # Kubernetes YAML manifests (CRD, RBAC, Deployment, etc.)
  backup_operator/        # Python source (named to avoid collision with stdlib `operator`)
    handlers.py           # Kopf event handlers (create/update/delete/resume/timer)
    cronjob.py            # CronJob manifest builder
    validation.py         # Spec validation (cron expression, PVC existence)
    status.py             # Status subresource update helpers
    metrics.py            # Prometheus metrics definitions
  Dockerfile
  requirements.txt
```

## Conventions

- **Error handling**: Use `kopf.PermanentError` for non-retryable errors (invalid cron, bad spec). Use `kopf.TemporaryError` for transient failures (API timeouts). Let unhandled exceptions trigger Kopf's default retry with backoff.
- **Idempotency**: All reconciliation must be idempotent. Always compare desired state with actual state before patching.
- **Owner references**: Every child resource (CronJob) must have an `ownerReference` pointing to its BackupPolicy for garbage collection.
- **Status**: Always update `status.observedGeneration` and `status.conditions` at the end of every reconciliation.
- **Logging**: Use `kopf`'s built-in logger (passed to handlers). Log at INFO for reconciliation lifecycle events, WARNING for recoverable issues, ERROR for failures.
- **Metrics**: Instrument every reconciliation with Prometheus counters/histograms via `operator/metrics.py`.

## Running Locally

```bash
pip install -r requirements.txt
kopf run backup_operator/handlers.py --verbose --standalone
```

## Testing

Apply the example resource and observe operator logs:

```bash
kubectl apply -f manifests/crd.yaml
kubectl apply -f manifests/example-backuppolicy.yaml
```
