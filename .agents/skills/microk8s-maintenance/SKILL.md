---
name: microk8s-maintenance
description: Maintain the Raspberry Pi MicroK8s node, plan upgrades and certificate renewals, recover an interrupted MariaDB upgrade, or review registry cleanup and VPS backup retention.
---

# MicroK8s maintenance

Follow [AGENTS.md](../../../AGENTS.md) for access and local checks. Use the
[cluster inventory](../../../docs/cluster.md) to distinguish host tasks from Kubernetes workloads.
Check the SSH target, remote checkout and backup downloader in the
[local settings](../../../AGENTS.md#local-settings) when working on the Pi.
Even a cleanup preview can contact the live registry or read backup metadata on the Pi.

## Node and certificates

- For [MicroK8s updates](../../../docs/k8s-update.md), compare the installed snap channel with the
  intended target. Treat version numbers in setup and upgrade examples as historical.
  A system update, a snap refresh and a MicroK8s channel change have different scopes.
- For [certificate renewal](../../../docs/refresh-certs.md), identify the expiring certificate
  before selecting the matching command. Avoid printing keys or kubeconfig contents.
- This is a single node. Plan for interruption and verify node readiness, storage bindings,
  ingress and affected workloads afterwards. Reinstalling MicroK8s alone cannot restore local data.

## MariaDB upgrade or recovery

- Follow the [MariaDB runbook](../../../docs/mysql.md). Keep the ARM64 build and push on the Mac
  separate from the upgrade on the Pi. Preserve the previous image and an off-host backup.
- [upgrade-mariadb.sh](../../../scripts/upgrade-mariadb.sh) orchestrates the outage.
  Its deploy step assumes stopped workloads and a bound `default/mariadb-pvc`. Resolve the
  actual PV and host path from that claim. Before upgrade, run the read-only
  `sudo python3 -B scripts/check-mariadb-storage.py --require-primary` on the owner.
  Keep the node, PV and claim UID checks intact even with the database stopped.
  Preserve legacy run directories without those IDs for manual recovery.
- If SSH drops, check whether the process is still running. Inspect the matching run's `phase`
  and `result` under `/var/tmp/kubedev-mariadb/upgrade.*` before deciding on recovery.
  Preserve the run directory and avoid starting a second upgrade or a Tracker rollout.
- Rollback requires `state-ready` in that run directory. If `upgrade-attempted` exists,
  rollback also requires `backup-ready` and restores the verified archive, discarding
  subsequent writes. Check the impact before restoring. Verify the database version,
  application connectivity, replica counts and original set of enabled CronJobs afterwards.

## Disk pressure and retention

Use the [cleanup runbook](../../../docs/cleanup.md) to identify what occupies the disk.

- [Registry cleanup](../../../scripts/cleanup-registry-images.sh) tries plain `kubectl` before
  MicroK8s. Verify the selected cluster and review protected and rollback tags in the preview.
  `--apply` deletes manifests. Adding `--garbage-collect` reclaims space and can restart the registry.
  Avoid concurrent builds, pushes or deployments. Check readiness and the previous write mode
  even after failure. The containerd cache is separate and managed by kubelet.
- [VPS retention](../../../scripts/cleanup-vps-backups.py) runs from the
  [host crontab](../../../maintenance/vps-backup-retention.cron). Preview each database's retention
  before deletion. Investigate stale, empty or future-dated backups at the downloader first.
  A successful retention run does not establish that the Pi's own database is recoverable.
