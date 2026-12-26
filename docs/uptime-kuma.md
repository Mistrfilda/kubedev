# Uptime Kuma

After [primary placement](ansible.md#workload-placement), deploy
[Uptime Kuma](https://github.com/louislam/uptime-kuma) from the primary with
[`bash scripts/deploy-uptime-kuma.sh`](../scripts/deploy-uptime-kuma.sh).
It checks the current binding and creates a missing claim on first installation.
The steps below describe how to apply the manifests manually.

## Create the namespace

Run this command from the repository root.

```shell
python3 -B scripts/check-placement.py uptime-kuma
microk8s kubectl apply -f namespace/uptime-kuma-namespace.yaml
```

## Create the claim on a fresh install

Skip this step if the claim already exists. The default `microk8s-hostpath`
class provisions the disk when the first pod is scheduled on the primary.
Leave the unrelated static `uptime-kuma-pv` unused.

```shell
microk8s kubectl create -f volumes/uptime-kuma-pvc.yaml
```

## Deploy the StatefulSet and Service

```shell
microk8s kubectl apply -f deployment/uptime-kuma-deployment.yaml
microk8s kubectl apply -f services/uptime-kuma-service.yaml
```
