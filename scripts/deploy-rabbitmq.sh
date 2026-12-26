#!/bin/bash

set -eu
KUBEDEV_ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
python3 -B "$KUBEDEV_ROOT/scripts/check-placement.py" rabbitmq

microk8s kubectl apply -f "$KUBEDEV_ROOT/namespace/rabbitmq-namespace.yaml"
microk8s kubectl apply -f "$KUBEDEV_ROOT/services/rabbitmq-service.yaml"
microk8s kubectl apply -f "$KUBEDEV_ROOT/deployment/rabbitmq-deployment.yaml"
