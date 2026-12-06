#!/usr/bin/env bash
# Creates the kind cluster with Prometheus, Chaos Mesh and the demo app.
# Usage: KIND=path/to/kind HELM=path/to/helm bash setup.sh
set -euo pipefail
export MSYS_NO_PATHCONV=1  # keep Git Bash from rewriting /run/... paths on Windows
cd "$(dirname "$0")"
KIND=${KIND:-kind}
HELM=${HELM:-helm}

"$KIND" get clusters | grep -qx recovery || "$KIND" create cluster --config kind.yaml --wait 120s
kubectl config use-context kind-recovery

docker build -t recovery-app:1 ../app
"$KIND" load docker-image recovery-app:1 --name recovery

"$HELM" repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
"$HELM" repo add chaos-mesh https://charts.chaos-mesh.org >/dev/null 2>&1 || true
"$HELM" repo update >/dev/null

"$HELM" upgrade --install prometheus prometheus-community/prometheus \
  -n monitoring --create-namespace -f prometheus-values.yaml --wait --timeout 10m

"$HELM" upgrade --install chaos-mesh chaos-mesh/chaos-mesh -n chaos-mesh --create-namespace \
  --set chaosDaemon.runtime=containerd \
  --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
  --set dashboard.create=false --wait --timeout 10m

kubectl apply -f app.yaml
kubectl -n shop rollout status deploy/backend --timeout=180s
kubectl -n shop rollout status deploy/frontend --timeout=180s
echo "setup complete"
