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
With both flags, the script checks for exactly one readable, nonempty registry
configuration before deleting manifests. It supports `/etc/docker/registry/config.yml`
on Distribution 2 and `/etc/distribution/config.yml` on
[Distribution 3](https://github.com/distribution/distribution/releases/tag/v3.0.0).
It temporarily switches the registry to read-only mode, rechecks the configuration
path after the rollout and restores the previous write mode after garbage collection.
Schedule cleanup outside builds, pushes and deployments.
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

The VPS downloader runs at 03:00. At 04:00, retention keeps the last 30 calendar days
and one backup per database for each of the 12 most recent months with backups.
Manage both jobs through [Ansible](ansible.md#prepare-host-maintenance).
The [sample crontab entry](../maintenance/vps-backup-retention.cron) is for reference only.
Installing it alongside the managed job would run retention twice.

On the Pi, preview retention using the directory that contains `pi_vps_downloader`.
Replace the [example inventory](../ansible/inventory.example.yml) path with your own.

```bash
python3 scripts/cleanup-vps-backups.py --backup-dir /srv/vps-backups --verbose
```

Confirm the directory and `DRY RUN` mode, then review the `KEEP` and `DELETE` entries
for each database before enabling the scheduled job. For a manual cleanup, add
`--apply` to the same command only after reviewing the preview. The scheduled job
also uses `--apply` to delete files.
