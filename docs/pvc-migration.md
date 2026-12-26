# Moving Tracker files to NFS

The [smoke test](nfs.md) uses disposable data on its own PVC. Plan each application
migration separately and keep the original PVC bound.

## What must move together

Create a **new, distinct** PVC in `default` for each source. Use `ReadWriteMany` for
logs and Puppeteer, and a separate [read-only volume for OAuth](#oauth-permissions).
Each destination needs its own directory. Only the Nginx destination is defined so far.

| Original PVC | Destination PVC | Workloads to switch together |
|---|---|---|
| `my-pt-pvc` | [`my-pt-nginx-log-nfs`](../volumes/my-portfolio-tracker-nginx-log-nfs-pvc.yaml) | [Nginx](../deployment/my-portfolio-tracker-nginx-deployment.yaml) logs |
| `my-pt-log-pvc` | `my-pt-log-nfs` | [PHP](../deployment/my-portfolio-tracker-php-deployment.yaml), [Morris](../deployment/moriss-app-log-viewer-deployment.yaml) and all 17 Tracker CronJobs |
| `my-pt-puppeter-pvc` | `my-pt-puppeter-nfs` | PHP and 15 CronJobs, including both queue consumers. Only `php-work-report-generate` and `php-redis-cache-gc` omit this mount. |
| `my-pt-oauth-pvc` | `my-pt-oauth-nfs` | PHP and its OAuth init container. Copy the keys manually, last. |

Include suspended templates, one-off Jobs and both [scheduled](../cronjobs/my-portfolio-tracker-cronjobs.yaml)
and [consumer](../cronjobs/my-portfolio-tracker-queues-consumers.yaml) manifests.

## Before copying

- Verify the context and [actual bindings](cluster.md#data-storage) in both directions.
  Record PVC and PV names and UIDs, claim references, source node affinity, host path,
  destination CSI handle and reclaim policies privately. Verify both claims are
  bound and the destination is empty. The four original PVs had `Delete` at the
  last check. Never delete or recreate these claims. Verify `Retain` on new PVs.
- Check free space and inodes for both copies and ongoing growth. The NFS export
  and original volumes share one NVMe drive. Verify a recoverable off-device copy
  before switching. Test access from each intended node with the actual container
  UIDs and GIDs, including log rotation and file creation.

## Nginx logs

**Completed on 26 December 2026.** The only writer, `default/nginx-deployment`,
now uses `my-pt-nginx-log-nfs`. Both original logs were verified against an
off-device archive and the NFS copy. The old `my-pt-pvc` remains bound and
unused. New entries exist only on NFS. Do not repeat the copy over live logs.

The new claim requests 3 GiB from `nfs-shared`. Verify the new PV uses the claim UID in its
directory name, the expected server and `Retain`. Keep the test claim separate.

1. Pause releases. Check that the image, replica count and selector match the
   running Deployment. Test both log files with the same Nginx image in a
   temporary pod outside the Service selector. Remove the test pod and its
   synthetic files before copying.
2. Record the original replica count. Scale only Nginx to zero and wait for its
   pods to disappear. Follow the [copy checks](#copy-and-switch) below for
   `access.log` and `error.log`. Preserve the CSI directory owner and mode.
3. Check permissions on the destination. The original root-owned `0644` files
   prevent the root-squashed master from appending. Verify that the master and
   workers can reopen the logs using their actual numeric identities. On the
   verified image the worker runs as `101:101`. The directory retained
   `65534:65534` and `0770` with an access ACL of `user:101:r-x`. The two
   destination files use `101:65534` and `0660`. Recheck these identities
   on image changes and when rotating logs.
4. Change only `log-data` to the new claim and restore the replica count. Check
   the rollout, ready Service endpoint and growth of the new access log after
   a request for `/robots.txt`. Verify the old copy is unchanged.

The [release script](../scripts/deploy-my-portfolio-tracker.sh) reapplies the
Deployment from the Pi checkout. Keep releases paused until that checkout
references the new claim. Running an older manifest can silently move logging
back to the old PVC.

## OAuth permissions

Leave OAuth on the original PVC while moving logs and Puppeteer. During a separate
maintenance window, manually copy the [three existing keys](my-portfolio-tracker.md#oauth-keys)
on the primary into a restricted destination outside the test export. Never print
or regenerate them. Preserve the current `www-data` owner (`33:33`), directory mode
`0700` and file modes `0600`. Verify the PHP worker can traverse `/var/resources`
and read all three files. Recheck the numeric identity if the PHP image changes.

Before switching PHP, remove the [init container's](../deployment/my-portfolio-tracker-php-deployment.yaml)
ownership and mode changes for the new mount. Keep `root_squash` enabled and
mount the keys read-only. Verify sign-in and an existing token after switching.
Keep the original PVC for rollback.

## Copy and switch

1. Pause releases and record replica counts and suspension flags. Drain traffic,
   suspend affected CronJobs, wait for running Jobs and consumers to finish and stop
   affected pods. Confirm no writers remain. The [release script](../scripts/deploy-my-portfolio-tracker.sh)
   reapplies the OAuth claim and schedules, creates Jobs and restarts consumers.
   Keep it paused until its inputs reflect the new bindings.
2. On the primary, use a read-only view of the old volume. Copy into the verified
   **new PV's directory**, never the export root. Both paths are local to the
   NFS server, so a host-side transfer can preserve ownership without disabling
   root squashing. Dry-run the copy first. Preserve numeric ownership, modes,
   timestamps, links, ACLs and extended attributes. Compare the two trees in both
   directions, checking relative paths, file counts, sizes, checksums and metadata
   privately. Stop on any difference. Keep both copies if interrupted.
3. Update all affected workload references while writers are stopped. Start only
   the necessary pods and verify mounts, logs, Morris, browser files or existing
   OAuth sessions as applicable. Restore traffic, replicas and the original schedule
   states after checking for missed runs. Keep previously suspended jobs suspended.

## Rollback

Before any writes to the new volume, restore the original references and verify the
old mounts. After **any** new writes, including startup logs, stop writers again,
preserve both versions and reconcile changes into a separately verified recovery
copy before switching back. A blind switch loses access to newer data. Keep both
claims until a separate retirement decision.
