# Uptime Kuma

To deploy [Uptime Kuma](https://github.com/louislam/uptime-kuma) on the Pi, use
[`./scripts/deploy-uptime-kuma.sh`](../scripts/deploy-uptime-kuma.sh).
The steps below describe how to apply the manifests manually.

## Create the namespace

Run this command from the repository root.

```shell
kubectl apply -f namespace/uptime-kuma-namespace.yaml
```

## Create the persistent volume and claim

Run these commands from `volumes/`.

```shell
microk8s kubectl apply -f uptime-kuma-pv.yaml
microk8s kubectl apply -f uptime-kuma-pvc.yaml
```

## Deploy the StatefulSet and Service

Return to the repository root.

```shell
microk8s kubectl apply -f deployment/uptime-kuma-deployment.yaml
microk8s kubectl apply -f services/uptime-kuma-service.yaml
```
