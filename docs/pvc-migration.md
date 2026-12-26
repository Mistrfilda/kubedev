# Moving Tracker files to NFS

The [smoke test](nfs.md) uses disposable data on its own PVC. The migration below
is complete. See [retirement](#retirement) for the current recovery options.

## What must move together

Create a **new, distinct** PVC in `default` for each source. Use `ReadWriteMany` for
logs and Puppeteer, and a separate [read-only volume for OAuth](#oauth-permissions).
All four destinations are active on the primary as of 26 December 2026.
Each has its own directory and a `Retain` PV. The original names below are historical.

| Original PVC | Destination PVC | Workloads to switch together |
|---|---|---|
| `my-pt-pvc` | [`my-pt-nginx-log-nfs`](../volumes/my-portfolio-tracker-nginx-log-nfs-pvc.yaml) | [Nginx](../deployment/my-portfolio-tracker-nginx-deployment.yaml) logs |
| `my-pt-log-pvc` | [`my-pt-log-nfs`](../volumes/my-portfolio-tracker-log-nfs-pvc.yaml) | [PHP](../deployment/my-portfolio-tracker-php-deployment.yaml), [Morris](../deployment/moriss-app-log-viewer-deployment.yaml) and all 17 Tracker CronJobs |
| `my-pt-puppeter-pvc` | [`my-pt-puppeter-nfs`](../volumes/my-portfolio-tracker-puppeter-nfs-pvc.yaml) | PHP and 15 CronJobs, including both queue consumers. Only `php-work-report-generate` and `php-redis-cache-gc` omit this mount. |
| `my-pt-oauth-pvc` | [`my-pt-oauth-nfs`](../volumes/my-portfolio-tracker-oauth-nfs-pvc.yaml) | PHP and its OAuth init container. Copy the keys on the server, last. |

Include suspended templates, one-off Jobs and both [scheduled](../cronjobs/my-portfolio-tracker-cronjobs.yaml)
and [consumer](../cronjobs/my-portfolio-tracker-queues-consumers.yaml) manifests.

## Before copying

- Verify the context and [actual bindings](cluster.md#data-storage) in both directions.
  Record PVC and PV names and UIDs, claim references, source node affinity, host path,
  destination CSI handle and reclaim policies privately. Verify both claims are
  bound and the destination is empty. The four original PVs had `Delete` during
  migration. Keep the sources bound until a separate retirement decision.
  Verify `Retain` on new PVs.
- Check free space and inodes for both copies and ongoing growth. The NFS export
  and original volumes share one NVMe drive. Verify a recoverable off-device copy
  before switching. Test access from each intended node with the actual container
  UIDs and GIDs, including log rotation and file creation.

## Nginx logs

**Completed on 26 December 2026.** The only writer, `default/nginx-deployment`,
now uses `my-pt-nginx-log-nfs`. Both original logs were verified against an
off-device archive and the NFS copy. New entries exist only on NFS.
Do not repeat the copy over live logs.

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
references the new claim. An older manifest can leave pods waiting for a retired PVC.

## PHP logs and Puppeteer

The migration copied 234 log files and 1,694 Puppeteer files while writers were
stopped. The local archive on the primary contains these two trees only.
It shares the NVMe with the PVCs. An independent recovery copy is still needed.

On a fresh volume, identify each directory by its bound PV's
`spec.csi.volumeAttributes.subdir`. Verify the server and share first. Apply
these permissions **on the server**, only to the matching volume directory.
Keep the CSI directory owner `65534:65534` and mode `0770`. Recheck numeric IDs
on image changes. Never apply these ACLs recursively to the export.

| Volume | Directory ACL and application checks |
|---|---|
| PHP logs | Grant `user:33:rwx` and `user:100:r-x`. Use default ACL `user::rwx,user:100:r-x,group::---,mask::r-x,other::---` for newly created files and directories. Check append with a lock, log rotation and access as Morris (UID 100). |
| Puppeteer | Grant `user:33:rwx`. PHP must own mutable JSON files to change their permissions. Two root-owned JSON files were reassigned to `33:33` on the destination after verification. Check creation, chmod, rename and deletion with test data. |

During maintenance, suspend the two queue consumer schedules first. Let active
jobs finish. Record the enabled jobs before suspending the other writers.
Check pending Jobs and manually started Jobs too. Stop Nginx, PHP and Morris
before the final copy. Update the stopped workload templates and suspended jobs.
Restore PHP and Morris first, then Nginx and the original schedules. Check for
missed runs. The migration restored 13 enabled schedules and four suspended ones.

## OAuth permissions

The [dedicated export](nfs.md#prepare-the-oauth-export) serves the original OAuth
files read-only. The keys were copied locally on the primary after the other
two trees. They were excluded from the archive. Keep `root_squash` enabled.
The active export and the retained hostpath PV share one disk. A separate
secure recovery copy remains outstanding.

Preserve the [three original keys](my-portfolio-tracker.md#oauth-keys), owner
`33:33`, directory mode `0700` and file modes `0600`. Never print or regenerate
them during recovery. The PHP init container runs as `www-data` and checks
traversal, file type and readability. Both mounts are read-only. Test access
on an empty target with synthetic files first. A successful discovery endpoint
check does not verify a real sign-in or an existing token.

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

## Retirement

On 26 December 2026, after a successful release using NFS, we removed all four
original Tracker PVCs in `default`. The eight remaining PVCs kept their bindings.

- MicroK8s reclaimed the original Nginx, PHP log and Puppeteer PVs and their
  directories. The Nginx archive on the Mac and the PHP log and Puppeteer archive
  on the Pi contain only data up to the migration.
- Before removing `my-pt-oauth-pvc`, we changed its bound PV to `Retain`.
  The original PV is intentionally `Released`. Identify it by the claim reference
  `default/my-pt-oauth-pvc`, its original UID and the `microk8s-hostpath` class.
  Preserve the reference and the directory. All three files remained in place
  with unchanged metadata. The live claim is `my-pt-oauth-nfs`.
- Fourteen completed pods still referenced the old claims. We checked their
  successful exits and completed Jobs before deleting those pods. Kubernetes
  then released the protected claim normally. The Jobs remained in history.

## Rollback

For an application rollback, keep the current NFS volumes, read-only OAuth
mounts and init check. Older ReplicaSets and completed Jobs may refer to retired
claims. Inspect the pod template before using a previous revision. Recreating
an old PVC by name does not restore its files.

For a future storage migration, keep both claims until retirement. Before the
first write to the new volume, rollback can restore the original references.
After any writes, including startup logs, stop writers again, preserve both
versions and reconcile changes into a separately verified recovery copy before
switching back.
