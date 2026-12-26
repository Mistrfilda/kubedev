#!/bin/bash

set -eu
KUBEDEV_ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
python3 -B "$KUBEDEV_ROOT/scripts/check-placement.py" uptime-kuma

microk8s kubectl apply -f "$KUBEDEV_ROOT/namespace/uptime-kuma-namespace.yaml"
claim="$(microk8s kubectl -n uptime-kuma get pvc/uptime-kuma-pvc --ignore-not-found -o name)"
if [ -z "$claim" ]; then
    microk8s kubectl create -f "$KUBEDEV_ROOT/volumes/uptime-kuma-pvc.yaml"
fi
microk8s kubectl apply -f "$KUBEDEV_ROOT/services/uptime-kuma-service.yaml"
microk8s kubectl apply -f "$KUBEDEV_ROOT/deployment/uptime-kuma-deployment.yaml"
