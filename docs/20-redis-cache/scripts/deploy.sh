#!/usr/bin/env bash
# Deploy the isolated redis-lab (master/replica + Sentinel, Redis Cluster, cache-lab).
# Does NOT touch existing argocd/deeptutor/compassio Redis instances.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHAPTER_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
MANIFESTS="${CHAPTER_DIR}/assets/manifests"

echo "[1/5] namespace / secret / quota"
kubectl apply -f "${MANIFESTS}/00-namespace.yaml"

echo "[2/5] Sentinel stack (3 data nodes + 3 sentinels, PVC + headless services)"
kubectl apply -f "${MANIFESTS}/01-sentinel-stack.yaml"

echo "[3/5] Redis Cluster stack (6 pods + init Job)"
kubectl apply -f "${MANIFESTS}/02-cluster-stack.yaml"

echo "[4/5] cache-lab ConfigMap + Deployment"
# The committed ConfigMap is in sync with assets/app/*.py. If you edit the Python
# sources, regenerate it with:
#   kubectl create configmap cache-lab-code -n redis-lab \
#     --from-file=app.py="${CHAPTER_DIR}/assets/app/app.py" \
#     --from-file=loadgen.py="${CHAPTER_DIR}/assets/app/loadgen.py" \
#     --from-file=seed_bigkeys.py="${CHAPTER_DIR}/assets/app/seed_bigkeys.py" \
#     --from-file=cluster_probe.py="${CHAPTER_DIR}/assets/app/cluster_probe.py" \
#     --dry-run=client -o yaml > "${MANIFESTS}/03-cache-lab-configmap.yaml"
kubectl apply -f "${MANIFESTS}/03-cache-lab-configmap.yaml"
kubectl apply -f "${MANIFESTS}/04-cache-lab.yaml"

echo "[5/5] waiting for pods and cluster initialization"
kubectl wait --for=condition=ready pod -l app=redis-sentinel -n redis-lab --timeout=180s
kubectl wait --for=condition=ready pod -l app=sentinel -n redis-lab --timeout=180s
kubectl wait --for=condition=ready pod -l app=redis-cluster -n redis-lab --timeout=180s
kubectl wait --for=condition=complete job/redis-cluster-init -n redis-lab --timeout=240s
kubectl rollout status deployment/cache-lab -n redis-lab --timeout=120s

echo "lab deployed. pods:"
kubectl get pods -n redis-lab -o wide
