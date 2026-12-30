#!/usr/bin/env bash
# Delete the isolated redis-lab namespace and everything in it (Pods, PVCs,
# Chaos CRs, Services, ConfigMaps/Secrets). Does NOT touch existing
# deeptutor/compassio/argocd Redis instances or the Chaos Mesh platform itself.
set -euo pipefail

if [ "${1:-}" != "--yes" ]; then
  echo "This will delete namespace redis-lab (including PVCs and Chaos CRs)." >&2
  echo "Usage: $0 --yes" >&2
  exit 2
fi

echo "== deleting Chaos CRs in redis-lab (ignore if none) =="
kubectl delete podchaos,networkchaos --all -n redis-lab --ignore-not-found --wait=false || true

echo "== deleting namespace redis-lab =="
kubectl delete namespace redis-lab --wait=true --timeout=180s

if kubectl get namespace redis-lab >/dev/null 2>&1; then
  echo "ERROR: namespace redis-lab still exists" >&2
  exit 1
fi

echo "namespace redis-lab deleted."
echo "== existing Redis instances still present (read-only check) =="
kubectl get deploy -n deeptutor redis -o wide 2>/dev/null || true
kubectl get deploy -n compassio compassio-redis -o wide 2>/dev/null || true
kubectl get deploy -n argocd argocd-redis -o wide 2>/dev/null || true
