# BackupPolicy Kubernetes Operator

A minimal, production-aware Kubernetes Operator that manages backup schedules for PersistentVolumeClaims. Built with [Kopf](https://kopf.dev/) (Python).

---

## Table of Contents

1. [High-Level Design](#high-level-design)
2. [CRD Design](#crd-design)
3. [Controller / Reconciliation Logic](#controller--reconciliation-logic)
4. [CronJob Design](#cronjob-design)
5. [Status Design](#status-design)
6. [Deployment](#deployment)
7. [RBAC (Least Privilege)](#rbac-least-privilege)
8. [Observability](#observability)
9. [Alerting Strategy](#alerting-strategy)
10. [Scaling and Leader Election](#scaling-and-leader-election)
11. [Failure Handling](#failure-handling)
12. [Retention Strategy](#retention-strategy)
13. [Framework Choice: Kopf vs Operator SDK](#framework-choice-kopf-vs-operator-sdk)
14. [Tradeoffs and Future Improvements](#tradeoffs-and-future-improvements)

---

## High-Level Design

The operator watches `BackupPolicy` custom resources and reconciles each one into a Kubernetes `CronJob`. The CronJob simulates a backup by running a `busybox` container that logs execution. The operator validates inputs, manages the full create/update/delete lifecycle, and keeps the `BackupPolicy` status subresource current.

```
                   ┌─────────────────────┐
                   │   User / GitOps      │
                   │ (kubectl apply)      │
                   └──────────┬──────────┘
                              │ BackupPolicy CR
                              ▼
                   ┌─────────────────────┐
                   │  Kubernetes API      │
                   │  Server              │
                   └──────────┬──────────┘
                              │ Watch events
                              ▼
                   ┌─────────────────────┐
                   │  BackupPolicy        │
                   │  Operator (Kopf)     │
                   │                      │
                   │  1. Validate spec    │
                   │  2. Build CronJob    │
                   │  3. Create/Patch     │
                   │  4. Update status    │
                   └──────────┬──────────┘
                              │ ownerRef
                              ▼
                   ┌─────────────────────┐
                   │  CronJob             │
                   │  └─ Job → Pod        │
                   │     (busybox backup  │
                   │      simulation)     │
                   └─────────────────────┘
```

### Assumptions

- Backups are simulated (no real snapshot/copy logic).
- The operator is namespace-aware but deployed with cluster-wide permissions to watch all namespaces.
- PVC validation is advisory — a missing PVC produces a warning but does not block CronJob creation (the PVC may be created later).

---

## CRD Design

**API**: `ops.example.com/v1alpha1`, Kind: `BackupPolicy`

### Spec Fields

| Field       | Type    | Required | Description                                       |
|-------------|---------|----------|---------------------------------------------------|
| `schedule`  | string  | Yes      | Cron expression (e.g., `"0 2 * * *"`)             |
| `target`    | string  | Yes      | Name of the PersistentVolumeClaim to back up       |
| `retention` | integer | Yes      | Number of successful backup jobs to retain (>= 1)  |
| `suspend`   | boolean | No       | If `true`, the backup schedule is paused           |

### Status Fields

| Field                       | Type     | Description                                          |
|-----------------------------|----------|------------------------------------------------------|
| `observedGeneration`        | integer  | Last `.metadata.generation` the operator processed   |
| `lastScheduleTime`          | datetime | When the CronJob last triggered                      |
| `lastSuccessfulBackupTime`  | datetime | When the last backup job completed successfully      |
| `activeJobs`                | array    | Currently running job references                     |
| `conditions`                | array    | Standard conditions: `Ready`, `Error`                |

The CRD is defined in [`manifests/crd.yaml`](manifests/crd.yaml) with OpenAPI v3 schema validation, a status subresource, and printer columns for `kubectl get backuppolicies`.

---

## Controller / Reconciliation Logic

The controller uses Kopf's decorator-based handlers:

| Event                  | Handler          | Action                                              |
|------------------------|------------------|-----------------------------------------------------|
| CR created             | `@kopf.on.create`| Validate spec → create CronJob → set Ready status   |
| CR spec changed        | `@kopf.on.update`| Validate spec → patch CronJob → update status        |
| Operator (re)started   | `@kopf.on.resume`| Re-reconcile all existing CRs on startup             |
| CR deleted             | `@kopf.on.delete`| Log deletion; CronJob garbage-collected via ownerRef |
| Every 60s per CR       | `@kopf.timer`    | Refresh activeJobs, lastScheduleTime from CronJob    |

### Reconciliation Flow

```
on_create / on_update / on_resume
  │
  ├─ 1. validate_spec(spec, namespace)
  │     ├─ validate_cron(schedule)     → PermanentError if invalid
  │     ├─ validate_pvc(target, ns)    → Warning if PVC missing (advisory)
  │     └─ validate_retention(n)       → PermanentError if < 1
  │
  ├─ 2. build_cronjob(...)            → desired CronJob manifest
  │
  ├─ 3. read existing CronJob
  │     ├─ exists → patch_namespaced_cron_job (idempotent update)
  │     └─ 404   → create_namespaced_cron_job
  │
  ├─ 4. patch BackupPolicy status     → Ready / Error / Warning conditions
  │
  └─ 5. Record Prometheus metrics     → counters, histograms
```

**Idempotency**: The operator always computes the full desired state and patches. Running the same reconciliation twice produces the same result.

---

## CronJob Design

Each `BackupPolicy` maps to exactly one `CronJob` named `backup-<policy-name>`.

Key properties:
- **ownerReferences**: Points to the parent BackupPolicy with `blockOwnerDeletion: true`, enabling automatic garbage collection when the CR is deleted.
- **concurrencyPolicy**: `Forbid` — prevents overlapping backup runs.
- **successfulJobsHistoryLimit**: Set to `spec.retention` to control how many completed Job objects Kubernetes keeps.
- **Container**: `busybox:1.36` that logs the backup simulation.

See [`backup_operator/cronjob.py`](backup_operator/cronjob.py) for the template builder.

---

## Status Design

The status subresource provides operational visibility:

**Conditions** follow the standard Kubernetes condition pattern:

- **`Ready = True`**: CronJob is in sync with the spec.
- **`Ready = True` + warning message**: Reconciled but with non-blocking issues (e.g., missing PVC).
- **`Ready = False` + `Error = True`**: Reconciliation failed (invalid cron, API error).

**`observedGeneration`** lets consumers (dashboards, CI) detect whether the operator has processed the latest spec change by comparing it to `metadata.generation`.

**`lastScheduleTime`** and **`lastSuccessfulBackupTime`** are refreshed every 60 seconds by the timer handler, pulling data from the CronJob's own status.

---

## Deployment

### Prerequisites

- Kubernetes 1.27+
- `kubectl` configured with cluster-admin access (for initial setup)

### Build the Container Image

```bash
docker build -t backuppolicy-operator:latest .
```

For a remote cluster, push to your registry:

```bash
docker tag backuppolicy-operator:latest <registry>/backuppolicy-operator:v0.1.0
docker push <registry>/backuppolicy-operator:v0.1.0
```

Update the image in `manifests/deployment.yaml` accordingly.

### Apply Manifests (Order Matters)

```bash
# 1. CRD must exist before any BackupPolicy resources
kubectl apply -f manifests/crd.yaml

# 2. Kopf peering CRD and resource (for leader election)
kubectl apply -f manifests/peering.yaml

# 3. RBAC (ServiceAccount, ClusterRole, ClusterRoleBinding)
kubectl apply -f manifests/rbac.yaml

# 4. Operator Deployment
kubectl apply -f manifests/deployment.yaml

# 5. (Optional) Example BackupPolicy
kubectl apply -f manifests/example-backuppolicy.yaml
```

### Verify

```bash
kubectl -n backuppolicy-system get pods
kubectl get backuppolicies -A
kubectl get cronjobs -A -l app.kubernetes.io/managed-by=backuppolicy-operator
```

---

## RBAC (Least Privilege)

Every permission is justified:

| Resource                   | Verbs                              | Reason                                    |
|----------------------------|------------------------------------|-------------------------------------------|
| `backuppolicies`           | get, list, watch, patch, update    | Read CRs and write back status            |
| `backuppolicies/status`    | get, patch, update                 | Update status subresource                 |
| `cronjobs`                 | get, list, watch, create, update, patch, delete | Manage child CronJobs        |
| `jobs`                     | get, list, watch                   | Track active/completed jobs for status    |
| `persistentvolumeclaims`   | get, list                          | Validate that the target PVC exists       |
| `events`                   | create, patch                      | Kopf posts Kubernetes events              |
| `clusterkopfpeerings`      | get, list, watch, patch            | Multi-operator peering coordination       |

The operator runs under a dedicated `ServiceAccount` (`backuppolicy-operator`) in the `backuppolicy-system` namespace. No `cluster-admin` or wildcard permissions.

---

## Observability

### Structured Logging

Kopf passes a `logger` to every handler. The operator logs at:
- **INFO**: Reconciliation lifecycle (`Created CronJob`, `Updated CronJob`, `Resumed`)
- **WARNING**: Non-blocking issues (PVC not found, advisory validation)
- **ERROR**: Failures (API errors, invalid specs)

All logs include the resource `namespace/name` for correlation.

### Prometheus Metrics

The operator exposes metrics on port `8080` via `prometheus_client`:

| Metric                                          | Type      | Labels                    | Description                           |
|-------------------------------------------------|-----------|---------------------------|---------------------------------------|
| `backuppolicy_reconciliation_total`              | Counter   | name, namespace, result   | Total reconciliation attempts         |
| `backuppolicy_reconciliation_duration_seconds`   | Histogram | name, namespace           | Reconciliation latency                |
| `backuppolicy_active_count`                      | Gauge     | namespace                 | Non-suspended BackupPolicies          |
| `backuppolicy_last_successful_backup_timestamp`  | Gauge     | name, namespace           | Unix epoch of last successful backup  |
| `backuppolicy_errors_total`                      | Counter   | name, namespace, error_type | Errors by category                  |

**Scraping**: The Deployment pod template includes `prometheus.io/scrape: "true"` and `prometheus.io/port: "8080"` annotations for automatic Prometheus discovery.

### Failure Detection

- **Status conditions**: External systems can watch for `Ready=False` or `Error=True` conditions on BackupPolicy resources.
- **Metrics**: A rising `backuppolicy_errors_total` or stale `backuppolicy_last_successful_backup_timestamp` indicates problems.
- **Kubernetes events**: Kopf automatically posts events to the resource, visible via `kubectl describe backuppolicy <name>`.

---

## Alerting Strategy

Recommended Prometheus alerting rules:

```yaml
# BackupPolicy stuck in error state for > 10 minutes
- alert: BackupPolicyError
  expr: |
    kube_customresource_status_condition{
      group="ops.example.com", kind="BackupPolicy",
      type="Error", status="True"
    } == 1
  for: 10m
  labels:
    severity: warning
  annotations:
    summary: "BackupPolicy {{ $labels.name }} has been in Error state for 10m"

# No successful backup in the last 26 hours (for a daily schedule)
- alert: BackupMissed
  expr: |
    time() - backuppolicy_last_successful_backup_timestamp > 93600
  for: 5m
  labels:
    severity: critical
  annotations:
    summary: "BackupPolicy {{ $labels.name }} has not completed in over 26 hours"

# Operator pod restarting frequently
- alert: OperatorCrashLooping
  expr: |
    rate(kube_pod_container_status_restarts_total{
      container="operator", namespace="backuppolicy-system"
    }[15m]) > 0
  for: 5m
  labels:
    severity: critical
  annotations:
    summary: "BackupPolicy operator is crash-looping"
```

---

## Scaling and Leader Election

### Single-Replica Model

The operator runs as **one active replica** with `strategy: Recreate`. This is the recommended Kopf deployment model. Reasons:

- CronJobs are Kubernetes-native and execute independently of the operator.
- Brief downtime during rollouts (~10-30s) does not affect running backups.
- Kopf re-reconciles all resources on startup via `@kopf.on.resume`, catching any drift.

### Kopf Peering (Leader Election)

Kopf uses a custom resource (`ClusterKopfPeering`) for coordination:

- Each operator instance announces itself with a priority.
- Lower-priority instances freeze when a higher-priority one is active.
- If two operators run at the same priority, both freeze and log warnings (safe but no-op).

For **warm standby** HA, deploy two replicas with different priorities:

```bash
# Primary
kopf run backup_operator/handlers.py --priority=100

# Standby
kopf run backup_operator/handlers.py --priority=50
```

The standby takes over within seconds if the primary pod is lost.

### Why Not Multiple Active Replicas?

Running multiple active operators for the same resources causes conflicting writes (double CronJob creation, status races). Kopf's peering prevents this by design.

---

## Failure Handling

### Retries and Backoff

Kopf provides built-in retry semantics:

- **Unhandled exceptions**: Automatically retried with exponential backoff (default: 1 minute).
- **`kopf.TemporaryError(message, delay=30)`**: Explicit retry after a specified delay. Used for transient failures (API timeouts, rate limiting).
- **`kopf.PermanentError(message)`**: No retry. Used for invalid specs (bad cron expression, negative retention). The resource is marked with `Error=True` condition.

### Invalid Resource Handling

Invalid specs are caught during validation and surfaced as:
1. A `kopf.PermanentError` (stops retries)
2. An `Error=True` + `Ready=False` status condition with a human-readable message
3. A Prometheus `backuppolicy_errors_total` increment
4. A Kubernetes event on the resource

The operator does **not** crash on bad input. Other valid BackupPolicies continue to be reconciled normally.

### Avoiding Hot Loops

- Kopf's built-in backoff prevents rapid re-reconciliation on repeated failures.
- `PermanentError` halts retries entirely for known-bad specs.
- The timer handler runs on a fixed 60-second interval, not in response to events.
- `concurrencyPolicy: Forbid` on CronJobs prevents overlapping backup runs.

---

## Retention Strategy

### Current Implementation

The operator sets `successfulJobsHistoryLimit` on the CronJob equal to `spec.retention`. Kubernetes automatically cleans up completed Job objects beyond this limit. This handles job-level retention natively.

### Real-World Design (Backups as External Artifacts)

In a production system where backups produce actual artifacts (snapshots, S3 objects, etc.), retention would require:

1. **Backup metadata tracking**: Each backup job writes a small `ConfigMap` or custom resource (`BackupRecord`) recording the artifact location, timestamp, and associated PVC.

2. **Retention controller** (timer-based):
   ```
   @kopf.timer("ops.example.com", "v1alpha1", "backuppolicies", interval=3600)
   def enforce_retention(spec, name, namespace, ...):
       records = list_backup_records(name, namespace)
       expired = records[spec["retention"]:]  # keep newest N
       for record in expired:
           delete_artifact(record.location)    # S3/snapshot API
           delete_backup_record(record.name)
   ```

3. **Garbage collection flow**:
   - List `BackupRecord` resources by label, sorted by creation time descending.
   - Keep the newest `retention` records; delete the rest.
   - Delete the associated external artifact before deleting the record (fail-safe: orphaned artifacts are cheaper than lost metadata).

4. **Finalizer pattern**: Add a finalizer to each `BackupRecord` to ensure the external artifact is deleted before the Kubernetes object is removed.

---

## Framework Choice: Kopf vs Operator SDK

| Criteria                | Kopf (Python)                        | Operator SDK (Go)                      |
|-------------------------|--------------------------------------|----------------------------------------|
| **Language**            | Python 3.10+                         | Go                                     |
| **Boilerplate**         | ~8 lines for a working operator      | Scaffolded project with generated code |
| **Learning curve**      | Low (decorators, plain functions)    | Medium-high (controller-runtime, Go)   |
| **Leader election**     | Built-in peering (priority-based)    | Built-in (lease-based)                 |
| **Retry/backoff**       | Built-in, configurable per handler   | Built-in via controller-runtime        |
| **Admission webhooks**  | Supported                            | Supported (code-generated)             |
| **Production maturity** | Stable v1, used at Zalando           | Industry standard, CNCF ecosystem      |
| **Best for**            | Small-medium operators, rapid dev    | Large-scale, performance-critical ops  |

**Decision**: Kopf, because the requirements prioritize clarity, reasoning about reconciliation, and operational design over raw performance. The operator manages CronJobs (low throughput, low frequency) where Python's overhead is negligible.

---

## Tradeoffs and Future Improvements

### Current Tradeoffs

- **Simulated backups**: CronJobs run `busybox echo`. Real backup logic (snapshots, uploads) would replace the container command.
- **PVC validation is advisory**: A missing PVC produces a warning but does not block CronJob creation. This avoids race conditions where the PVC is created after the BackupPolicy.
- **No admission webhook**: Validation happens during reconciliation, not at admission time. Invalid resources are accepted by the API server and then marked as errors by the operator.
- **Namespace-scoped watch by default**: The operator can watch all namespaces but is deployed in a single namespace. Cluster-scoped RBAC supports this.

### Future Improvements

- **Validating admission webhook**: Reject invalid `BackupPolicy` specs at apply time using Kopf's built-in webhook support.
- **Real backup integration**: Replace `busybox` with a container that calls the CSI snapshot API or uploads to S3/GCS.
- **BackupRecord CRD**: Track individual backup artifacts for proper retention management.
- **Multi-cluster support**: Federate backup policies across clusters using a hub-spoke model.
- **Helm chart**: Package manifests as a Helm chart with configurable values for image, namespace, and resource limits.
- **Unit tests**: Use Kopf's `KopfRunner` testing toolkit for in-memory integration tests.
- **Grafana dashboard**: Pre-built dashboard JSON for visualizing reconciliation metrics and backup health.
