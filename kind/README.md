# Kind-in-Docker Setup

Fully isolated Kubernetes development environment for the BackupPolicy operator.

## Quick Start

```bash
# Create cluster and deploy operator
docker compose --profile setup up kind-setup

# Start kubectl container for interactive use
docker compose --profile tools up -d kubectl

# Run kubectl commands
docker compose exec kubectl kubectl get backuppolicies -A
```

## How It Works

1. **kind-setup** -- Runs once to:
   - Install Kind and kubectl inside an Alpine container
   - Create a Kind cluster in Docker
   - Build the operator image from `../Dockerfile`
   - Load the image into Kind's containerd (no registry needed)
   - Apply all manifests and create test resources
   
2. **kubectl** -- Long-running container for cluster interaction

3. **kind-teardown** -- Deletes the cluster when done

## Requirements

- Docker with `/var/run/docker.sock` accessible
- Pip config at `~/.pip/pip.conf` for PyPI authentication

## Cleanup

```bash
docker compose --profile teardown up kind-teardown
docker compose down -v
```

See [`../KIND_DEPLOYMENT.md`](../KIND_DEPLOYMENT.md) for full documentation.
