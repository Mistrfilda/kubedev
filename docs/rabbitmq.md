# RabbitMQ

The examples use the original `1.0` tag. Before building, check the tag required by
the [RabbitMQ StatefulSet](../deployment/rabbitmq-deployment.yaml) and use it throughout.

## Build the image

Run the build from `docker/rabbitmq/`.

```shell
docker build -t my-rabbitmq-image:1.0 .
```

## Tag and push the image

Set `REGISTRY` in the build shell to the registry host and port from your
[local settings](cluster.local.example.md). Then tag and push the image.

```shell
docker tag my-rabbitmq-image:1.0 "${REGISTRY:?Set REGISTRY}/my-rabbitmq-image:1.0"
docker push "${REGISTRY:?Set REGISTRY}/my-rabbitmq-image:1.0"
```

## Deploy RabbitMQ

Run the deployment script from the repository root on the [primary](ansible.md#workload-placement).
The StatefulSet keeps its existing claim template. Fresh claims use the default
`microk8s-hostpath` class and wait for the first pod on the primary.

```shell
sh scripts/deploy-rabbitmq.sh
```
