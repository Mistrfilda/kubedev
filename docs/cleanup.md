# Managing disk space on the Raspberry Pi

Connect to the Pi using the deployment account and checkout path in your
[local settings](cluster.local.example.md). Run the commands from the repository
root. Once changes are available upstream, use `git pull` on the Pi to update the checkout.

## Manual registry cleanup

```bash
# 1. Preview what the script will keep and delete without making changes.
./scripts/cleanup-registry-images.sh

# 2. After reviewing the preview, delete old versions and reclaim disk space.
./scripts/cleanup-registry-images.sh --apply --garbage-collect

# 3. Check the results.
df -h /
/snap/bin/microk8s kubectl -n container-registry get pods
```

The script deletes old versions only from `my-portfolio-tracker-nginx` and
`my-portfolio-tracker-php`. It keeps the five most recent numeric versions,
versions used by current workloads and all non-numeric tags.
Older versions outside the retention policy may no longer be available for rollback.

Cleanup runs in two stages. Deleting manifests removes references to old images.
**Garbage collection then removes unused data from disk.** Use both flags for
routine maintenance because `--apply` alone does not free disk space.
The script temporarily switches the registry to read-only mode, restarts it and
restores write access. Schedule cleanup outside builds, pushes and deployments.
Even image pulls can briefly fail during the restart.
Registry cleanup is currently manual. Run it after many deployments or when
the registry grows.

On 27 October 2026, this procedure removed 59 tags and 47 manifests, followed by
5,884 unused data objects. Registry disk usage fell from about 109 GiB to 8.3 GiB.

## Local containerd cache

The containerd cache is separate from the registry. It occupied about 59 GiB
during the cleanup above and was left untouched. The kubelet manages this cache
and currently starts cleanup when disk usage exceeds 85%.
Do not manually delete files under `/var/snap`.

## Database backups

The VPS backup downloader listed in the local settings runs at 03:00.
The retention job runs at 04:00 from the same user's crontab. It keeps the last 30 days
of backups plus one backup for each of the 12 most recent months with available
backups. The crontab entry for running the job directly from the repository is in
[`maintenance/vps-backup-retention.cron`](../maintenance/vps-backup-retention.cron).

To preview the cleanup on the Pi and optionally apply it, run the following commands.

```bash
python3 scripts/cleanup-vps-backups.py
# Run only if you want to apply the changes shown in the preview.
python3 scripts/cleanup-vps-backups.py --apply
```
