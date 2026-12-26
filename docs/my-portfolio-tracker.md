# My Portfolio Tracker setup

## Restart the application and database

```shell
kubectl rollout restart deployment nginx-deployment
kubectl rollout restart deployment php-deployment
microk8s kubectl rollout restart statefulset mariadb
```

## Installation

My Portfolio Tracker runs in Docker containers. Build the images in the application
checkout and apply the manifests from the indicated directories in `kubedev`.
The examples use the original `1.0` tags. Match each tag to the corresponding
deployment manifest before publishing.

### 1. Create the volumes from the `volumes` directory

Nginx needs the [NFS server and CSI driver](nfs.md) and a bound
`my-pt-nginx-log-nfs` claim in `default`. Provision it before deploying Nginx.
For an existing installation, [copy and verify the logs](pvc-migration.md#nginx-logs)
before switching the Deployment. Keep the original `my-pt-pvc` bound.

```shell
microk8s kubectl apply -f my-portfolio-tracker-nginx-log-nfs-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-log-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-puppeter-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-oauth-pvc.yaml
```

### 2. Build the images

```shell
docker-compose build
```

### 3. Tag the images

Set `REGISTRY` in the build shell to the registry host and port from your
[local settings](cluster.local.example.md). Use the same shell for the push.

```shell
docker tag my-portfolio-tracker-php "${REGISTRY:?Set REGISTRY}/my-portfolio-tracker-php:1.0"
docker tag my-portfolio-tracker-nginx "${REGISTRY:?Set REGISTRY}/my-portfolio-tracker-nginx:1.0"
```

### 4. Push the images to the registry

```shell
docker push "${REGISTRY:?Set REGISTRY}/my-portfolio-tracker-php:1.0"
docker push "${REGISTRY:?Set REGISTRY}/my-portfolio-tracker-nginx:1.0"
```

### 5. Apply the Services from `services/`

```shell
kubectl apply -f my-portfolio-tracker-php-service.yaml
kubectl apply -f my-portfolio-tracker-nginx-service.yaml
```

### 6. Apply the Deployments from `deployment/`

```shell
kubectl apply -f my-portfolio-tracker-nginx-deployment.yaml
kubectl apply -f my-portfolio-tracker-php-deployment.yaml
```

### 7. Apply the CronJobs from `cronjobs/`

```shell
kubectl apply -f my-portfolio-tracker-cronjobs.yaml
kubectl apply -f my-portfolio-tracker-queues-consumers.yaml
```

### 8. Apply the Ingress configuration from `ingress/`

```shell
kubectl apply -f my-portfolio-tracker-nginx-ingress.yaml
```

## OAuth keys

The PHP pod mounts 1 GiB of `microk8s-hostpath` storage at `/var/resources/oauth` through
`my-pt-oauth-pvc`. The init container sets the directory owner to `www-data` and its mode
to `0700`, preserving existing keys. The application repository's `deploy-update-k8s-versions.sh`
script updates both PHP image tags in the Deployment.

The deployed application image must use the default path `resources/oauth` for
`api.oauth.keysDirectory`. Before switching from the old path `var/oauth`, move the
existing keys to the PVC, preserving their contents and permissions. **Generate keys
only on an empty volume.** Replacing the keys invalidates existing tokens and interrupts
sign-ins in progress.

From the root of this repository, apply the manifests in the following order.
On the cluster node, you can use `microk8s kubectl`.

```bash
kubectl -n default apply -f volumes/my-portfolio-tracker-oauth-pvc.yaml
kubectl -n default apply -f deployment/my-portfolio-tracker-php-deployment.yaml
kubectl -n default rollout status deployment/php-deployment
```

The `scripts/deploy-my-portfolio-tracker.sh` script automatically applies the PVC before
the Deployment. The PVC may remain `Pending` until a pod uses it (`WaitForFirstConsumer`).

For a new, empty volume, run this command once after the first deployment.

```bash
kubectl -n default exec deployment/php-deployment -c php-container -- \
    su -s /bin/sh www-data -c 'cd /var && bin/console oauth:keys:generate'
```

The command creates keys with mode `0600` and refuses to overwrite existing keys.
Subsequent deployments preserve the keys on the PVC. Previously registered OAuth
clients do not need to be recreated.

Check the PVC status and file permissions without printing the key contents.

```bash
kubectl -n default get pvc my-pt-oauth-pvc
kubectl -n default exec deployment/php-deployment -c php-container -- \
    ls -ld /var/resources/oauth /var/resources/oauth/private.key /var/resources/oauth/public.key /var/resources/oauth/encryption.key
```

Back up the keys separately and keep the PVC during routine deployments. The storage
class uses the `Delete` reclaim policy, so deleting the PVC can also delete its data.
[MicroK8s hostpath storage](https://canonical.com/microk8s/docs/addon-hostpath-storage)
stores data on a single node and provides no backup.

## Redis cache cleanup

The `php-redis-cache-gc` CronJob in `cronjobs/my-portfolio-tracker-cronjobs.yaml` runs
`php bin/console redis:cache:gc --no-interaction` daily at **03:15 Europe/Prague**.
It runs as `www-data` using the application's PHP image and Redis cache configuration.
The `scripts/deploy-my-portfolio-tracker.sh` script applies this CronJob.

The command removes metadata for expired cache entries and preserves valid cache entries,
sessions and locks. Redis expires the values independently. You can shorten the daily
interval based on how quickly metadata accumulates and how long cleanup takes.
The library recommends 15 minutes as a starting interval.

Runs cannot overlap (`concurrencyPolicy: Forbid`). Each Job has a 10-minute time limit
and no retries on failure (`backoffLimit: 0`). The output reports how many entries the
command checked and removed and how long it ran. Kubernetes automatically removes
finished Jobs after 24 hours.

After deployment, check the schedule and the result of the latest run.

```bash
kubectl --context microk8s -n default get cronjob php-redis-cache-gc
kubectl --context microk8s -n default get jobs --sort-by=.metadata.creationTimestamp
kubectl --context microk8s -n default logs job/<job-name> -c php-container
```
