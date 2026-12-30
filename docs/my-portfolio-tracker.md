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

Verify [primary placement](ansible.md#workload-placement) before starting pods.
The primary needs `kubedev.io/tracker-nfs=true` for PHP, Nginx, Morris and all
job templates. Only [monitoring, Harvest, the full data import and dividends](worker.md#move-selected-tracker-jobs)
also accept a worker with `kubedev.io/tracker-nfs=jobs`. Finish the staged
checks before applying the entire CronJob file on an existing cluster.
Prepare the [NFS server and CSI driver](nfs.md) and the [read-only OAuth
export](nfs.md#prepare-the-oauth-export) first. On an existing installation,
check the [migration record](pvc-migration.md) before touching any volume.
Apply only the four NFS claims below. The [retired hostpath claims](pvc-migration.md#retirement)
must stay absent. Preserve the released OAuth PV.

```shell
microk8s kubectl apply -f my-portfolio-tracker-nginx-log-nfs-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-log-nfs-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-puppeter-nfs-pvc.yaml
microk8s kubectl apply -f my-portfolio-tracker-oauth-nfs-pvc.yaml
microk8s kubectl -n default get pvc my-pt-nginx-log-nfs my-pt-log-nfs my-pt-puppeter-nfs my-pt-oauth-nfs
```

Verify all four bindings and [prepare the directory permissions](pvc-migration.md#php-logs-and-puppeteer)
on the server before starting workloads. Restore the [original OAuth keys](#oauth-keys)
before starting PHP. The release script applies only the OAuth claim automatically.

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

The [PHP Deployment](../deployment/my-portfolio-tracker-php-deployment.yaml)
mounts `my-pt-oauth-nfs` read-only at `/var/resources/oauth`. The image must use
`resources/oauth` for `api.oauth.keysDirectory`. The init container runs as
`www-data` and checks directory traversal and three nonempty readable files.
It cannot fix ownership or generate keys on this mount.

Restore the original files on the primary **before** deploying PHP. Follow the
[permissions checklist](pvc-migration.md#oauth-permissions). Replacing keys
invalidates tokens and can interrupt sign-ins. For a completely new installation,
generate keys once using the application’s provisioning procedure on private,
writable storage, then install them on the server. Keep an independent secure backup.

From the node, verify the binding and init result without printing key contents.

```bash
microk8s kubectl -n default get pvc my-pt-oauth-nfs
microk8s kubectl -n default rollout status deployment/php-deployment
microk8s kubectl -n default get pods -l app=my-pt-php-app -o jsonpath='{.items[*].status.initContainerStatuses[0].state.terminated.exitCode}'
```

Expect a bound volume, a ready rollout and exit code `0`. Verify sign-in and an
existing session separately. The permission check alone cannot validate a token.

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
