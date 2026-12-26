#!/bin/bash

set -eu
KUBEDEV_ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
python3 -B "$KUBEDEV_ROOT/scripts/check-placement.py" morris

microk8s kubectl apply -f "$KUBEDEV_ROOT/services/morris-app-log-viewer-service.yaml"
microk8s kubectl apply -f "$KUBEDEV_ROOT/deployment/moriss-app-log-viewer-deployment.yaml"
