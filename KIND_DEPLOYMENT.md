# Running the BackupPolicy Operator on Kind

Local development guide using Kind (Kubernetes IN Docker). Three methods are available:

1. **Docker Compose + Helm (recommended)** -- fully isolated, everything runs in Docker, deployed via Helm
2. **Manual Kind + Helm** -- requires Kind, kubectl, and Helm installed on the host
3. **Manual Kind + raw manifests** -- no Helm, applies manifests directly
4. **Run outside the cluster** -- fastest iteration, no Docker build needed

---

## Method 1: Docker Compose + Helm (Recommended)

Runs Kind inside Docker via a Compose setup in the `kind/` directory. Deploys the operator using the Helm chart in `charts/backuppolicy-operator/`. No Kind, kubectl, or Helm installation needed on your laptop -- only Docker.

### Prerequisites

- Docker 20.10+ with Docker Compose v2

```

### Quick Start

```bash
cd kind

# 1. Create cluster, build operator image, deploy via Helm
docker compose --profile setup up kind-setup

# 2. Start interactive kubectl container
docker compose --profile tools up -d kubectl

# 3. Interact with the cluster
docker compose exec kubectl kubectl get backuppolicies -A
docker compose exec kubectl kubectl get cronjobs -A
docker compose exec kubectl kubectl -n backuppolicy-system logs deploy/backuppolicy-operator
```

### What `kind-setup` Does

The setup service automates the full bootstrap:

1. Installs Kind, kubectl, Helm, and docker-cli inside an Alpine container
2. Creates a Kind cluster named `backuppolicy-local`
3. Builds the operator Docker image from the project root
4. Loads the image into Kind (no registry needed)
5. Runs `helm upgrade --install` to deploy CRDs, RBAC, peering, deployment, and an example BackupPolicy
6. Waits for the operator pod to become ready (`--wait`)

### Using kubectl

Once the `kubectl` service is running, use it as a prefix:

```bash
# Check BackupPolicy status
docker compose exec kubectl kubectl get backuppolicies -A

# Inspect a specific resource
docker compose exec kubectl kubectl get backuppolicy daily-db-backup -o yaml

# Check CronJobs created by the operator
docker compose exec kubectl kubectl get cronjobs -A -l app.kubernetes.io/managed-by=backuppolicy-operator

# Trigger a manual backup job
docker compose exec kubectl kubectl create job --from=cronjob/backup-daily-db-backup test-backup -n default

# Watch the job complete
docker compose exec kubectl kubectl get jobs -n default -w

# Check backup simulation logs
docker compose exec kubectl kubectl logs job/test-backup -n default

# Tail operator logs
docker compose exec kubectl kubectl -n backuppolicy-system logs -f deploy/backuppolicy-operator
```

### Testing Updates and Deletes

```bash
# Change the schedule to every 5 minutes
docker compose exec kubectl kubectl patch backuppolicy daily-db-backup -n default \
  --type merge -p '{"spec":{"schedule":"*/5 * * * *"}}'

# Verify the CronJob schedule was updated
docker compose exec kubectl kubectl get cronjob backup-daily-db-backup -n default \
  -o jsonpath='{.spec.schedule}'

# Suspend the backup
docker compose exec kubectl kubectl patch backuppolicy daily-db-backup -n default \
  --type merge -p '{"spec":{"suspend":true}}'

# Delete the BackupPolicy (CronJob is garbage-collected via ownerReferences)
docker compose exec kubectl kubectl delete backuppolicy daily-db-backup -n default

# Confirm CronJob was removed
docker compose exec kubectl kubectl get cronjobs -n default
```

### Checking Prometheus Metrics

```bash
# Port-forward from within the kubectl container
docker compose exec kubectl kubectl -n backuppolicy-system port-forward deploy/backuppolicy-operator 8080:8080 &

# Then from another terminal, curl through the kubectl container
docker compose exec kubectl curl -s http://localhost:8080/metrics | grep backuppolicy
```

### Re-building After Code Changes

If you modify the operator Python code, re-run the setup to rebuild and redeploy:

```bash
cd kind
docker compose --profile setup up kind-setup
```

The setup is idempotent -- it reuses the existing cluster and runs `helm upgrade --install` so only changed resources are updated.

### Teardown

```bash
cd kind

# Delete the Kind cluster and clean up
docker compose --profile teardown up kind-teardown

# Remove Docker Compose resources (volumes, networks)
docker compose down -v
```

---

## Method 2: Manual Kind + Helm

Requires Kind, kubectl, and Helm installed directly on your laptop.

### Prerequisites

| Tool | Minimum Version | Install |
|------|----------------|---------|
| Docker | 20.10+ | https://docs.docker.com/get-docker/ |
| Kind | 0.20+ | `go install sigs.k8s.io/kind@latest` or `brew install kind` |
| kubectl | 1.27+ | https://kubernetes.io/docs/tasks/tools/ |
| Helm | 3.12+ | https://helm.sh/docs/intro/install/ |

### Install

```bash
# Create cluster
kind create cluster --name backup-operator

# Build and load operator image
docker build -t backuppolicy-operator:latest .
kind load docker-image backuppolicy-operator:latest --name backup-operator

# Deploy via Helm
helm install backuppolicy-operator charts/backuppolicy-operator \
  --namespace backuppolicy-system --create-namespace \
  --set image.pullPolicy=Never
```

### Upgrade

After code or chart changes:

```bash
docker build -t backuppolicy-operator:latest .
kind load docker-image backuppolicy-operator:latest --name backup-operator

helm upgrade backuppolicy-operator charts/backuppolicy-operator \
  --namespace backuppolicy-system \
  --set image.pullPolicy=Never
```

### Uninstall

```bash
helm uninstall backuppolicy-operator --namespace backuppolicy-system
```

Note: Helm does not delete CRDs on uninstall (by design). To remove them:

```bash
kubectl delete crd backuppolicies.ops.example.com
kubectl delete crd clusterkopfpeerings.kopf.dev
```

### Verify

```bash
kubectl -n backuppolicy-system get pods
kubectl get backuppolicies -A
kubectl get cronjobs -A -l app.kubernetes.io/managed-by=backuppolicy-operator
```

### Cleanup

```bash
kind delete cluster --name backup-operator
```

---

## Method 3: Manual Kind + Raw Manifests (No Helm)

For users who prefer not to use Helm. Requires Kind and kubectl on the host.

### Prerequisites

| Tool | Minimum Version | Install |
|------|----------------|---------|
| Docker | 20.10+ | https://docs.docker.com/get-docker/ |
| Kind | 0.20+ | `go install sigs.k8s.io/kind@latest` or `brew install kind` |
| kubectl | 1.27+ | https://kubernetes.io/docs/tasks/tools/ |

### Setup

```bash
# Create cluster
kind create cluster --name backup-operator

# Build and load operator image
docker build -t backuppolicy-operator:latest .
kind load docker-image backuppolicy-operator:latest --name backup-operator

# Apply manifests in order
kubectl apply -f manifests/crd.yaml
kubectl apply -f manifests/peering.yaml
kubectl apply -f manifests/deployment.yaml
kubectl apply -f manifests/rbac.yaml

# (Optional) Create dummy PVC and example BackupPolicy
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: postgres-data-pvc
  namespace: default
spec:
  accessModes: ["ReadWriteOnce"]
  resources:
    requests:
      storage: 1Gi
EOF

kubectl apply -f manifests/example-backuppolicy.yaml
```

### Cleanup

```bash
kind delete cluster --name backup-operator
```

---

## Method 4: Run Outside the Cluster (Fastest Iteration)

For rapid development, run the operator on your host machine against Kind's API. This avoids the Docker build/load cycle entirely.

```bash
pip install -r requirements.txt
kopf run backup_operator/handlers.py --verbose --standalone
```

- `--standalone` disables Kopf peering (no need for the peering CRD).
- Kopf uses your local `~/.kube/config`, which Kind configures automatically.
- You still need to apply the CRD first: `kubectl apply -f manifests/crd.yaml`.

---

## Helm Chart Reference

The chart lives in `charts/backuppolicy-operator/` and packages all operator resources.

### Key Values

| Value | Default | Description |
|-------|---------|-------------|
| `image.repository` | `backuppolicy-operator` | Operator image name |
| `image.tag` | `latest` | Image tag |
| `image.pullPolicy` | `IfNotPresent` | Set to `Never` for Kind |
| `operator.logLevel` | `--verbose` | Kopf log level flag |
| `resources.requests.cpu` | `100m` | CPU request |
| `resources.requests.memory` | `128Mi` | Memory request |
| `resources.limits.cpu` | `250m` | CPU limit |
| `resources.limits.memory` | `256Mi` | Memory limit |
| `metrics.enabled` | `true` | Add Prometheus scrape annotations |
| `metrics.port` | `8080` | Metrics endpoint port |
| `kopfPeering.enabled` | `true` | Install Kopf peering CRD and CR |
| `exampleBackupPolicy.enabled` | `false` | Deploy example BackupPolicy + test PVC |

### Override Example

```bash
helm install backuppolicy-operator charts/backuppolicy-operator \
  --namespace backuppolicy-system --create-namespace \
  --set image.pullPolicy=Never \
  --set resources.limits.memory=512Mi \
  --set exampleBackupPolicy.enabled=true
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Pod stuck in `ErrImagePull` | Image not loaded into Kind | Re-run `docker compose --profile setup up kind-setup` or manually `kind load docker-image` |
| Pod `CrashLoopBackOff` with liveness probe failure | Probe endpoint returning 404 | Verify deployment uses `/metrics` as the liveness probe path |
| `error: the server doesn't have a resource type "backuppolicies"` | CRD not applied | Run `helm upgrade --install` or `kubectl apply -f manifests/crd.yaml` |
| PVC `Pending` forever | No default StorageClass provisioner | Install local-path provisioner: `kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.26/deploy/local-path-storage.yaml` |
| Operator logs show `kopf.PermanentError` | Invalid spec (bad cron, retention < 1) | Check the BackupPolicy spec: `kubectl get backuppolicy <name> -o yaml` |
| `kind-setup` fails to connect to Docker | Docker socket not mounted | Ensure Docker is running and `/var/run/docker.sock` is accessible |
| Helm hook fails with "no matches for kind ClusterKopfPeering" | CRD not yet registered | The chart uses a `post-install` hook to handle this; if running manually, wait for the CRD: `kubectl wait --for=condition=Established crd/clusterkopfpeerings.kopf.dev` |
