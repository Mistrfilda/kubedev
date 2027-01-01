# Preparing for Raspberry Pi recovery

This checklist covers the dependencies for recovering the [current node](cluster.md).
A full restore to a blank drive has yet to be automated or tested. The manifests
and scripts in this repository cover only part of the process.

## What to store off the Pi

- A consistent backup of the local MariaDB database with a tested import procedure.
  VPS downloads and upgrade archives on the same drive cannot guarantee recovery
  of the local database.
- The original OAuth keys, Uptime Kuma configuration and, depending on recovery
  requirements, RabbitMQ data and any other required volume contents. Verify the
  actual PVC-to-PV bindings using the [storage overview](cluster.md#data-storage).
- Back up the private [Kuma definitions](uptime-kuma.md#manage-the-monitoring-configuration)
  from `~/.config/kubedev/uptime-kuma.yml` separately from the Pi and the Mac.
  Keep the file private. History and accounts require the data backup.
- Private copies of `docs/cluster.local.md`, the Ansible inventory and the actual
  [VPS downloader file](ansible.md#prepare-host-maintenance) behind the local symlink.
  The [settings template](cluster.local.example.md) lists the details needed for recovery.
  Keep access to credentials and private configuration separate from these notes.
- Copies of the images in use or a tested way to rebuild the exact versions for ARM64.
  The registry uses the Pi's drive. This repository contains the Dockerfiles for MariaDB
  and RabbitMQ. Tracker builds PHP and Nginx. Check the availability of the Morris
  image separately.

## Recovery steps

1. **Determine whether the board failed or data was lost.** If the original NVMe
   drive is readable, preserve its contents first and check whether you can boot
   from it on the new board. Use separate media for a fresh installation.
2. **Set up access to the replacement host.** For a clean installation, follow the
   [first boot and SSH checklist](ansible.md#first-boot-and-ssh-access). Verify the host's
   identity and the IP assignment on the router. Disconnect the original host
   before reusing its address for SSH and the registry. Reserve a separate
   `pi_metallb_ip` for Traefik outside DHCP and all node addresses. Confirm
   the standalone DNS record for Tracker points to this address. For Wi-Fi, verify the
   [interface and dispatcher](ingress.md#optional-wi-fi-workaround).
3. **Restore the host configuration.** Check the clock, NTP synchronization and cgroups.
   At the last check, `cgroup_enable=memory` and `cgroup_memory=1` were active.
   Preserve the disk parameters of the new installation. Set up SSH, cron, Snap, Git,
   Python 3, curl and jq. [Prepare the checkout and downloader](ansible.md#prepare-host-maintenance)
   at the paths expected by the deploy scripts and local settings. Leave schedules off.
4. **Bring up MicroK8s.** Follow the [MicroK8s setup](ansible.md#prepare-microk8s) and
   [primary add-on checks](ansible.md#prepare-primary-add-ons). Use the [cluster overview](cluster.md) to check the version,
   user permissions, node status and required add-ons. Once Helm 3 and MetalLB
   are ready, [restore Traefik manually](../helm/traefik/README.md) and verify
   the [dedicated Service address](traefik.md#trace-a-request). Check the registry, then
   apply [primary placement](ansible.md#workload-placement) separately to label
   the Pi, pin the registry and restrict MetalLB announcements to the primary.
   Repeat the preview and expect `changed=0`. Verify storage and registry access
   from the Mac and node. Supply any missing images.
5. **Restore data before enabling writes.** Prepare the namespaces, services and storage.
   Verify the new PVC bindings and follow each service's restore procedure. To preserve
   the original OAuth identity, restore the keys to the correct PVC and verify permissions
   without printing the keys.
6. **Check the application before enabling scheduled tasks.** Verify database connectivity,
   queue availability, Valkey, [LAN routing](ingress.md#verify-from-the-lan) and sign-in.
   Check the [Kuma restore procedure](uptime-kuma.md#restore-after-a-disk-failure)
   and confirm the push endpoint before resuming scheduled jobs, consumers,
   monitoring and downloads.
   Verify a new backup and review the
   [retention preview](cleanup.md#database-backups) before scheduling deletion.

## Where routine deployment assumes an existing environment

- Prepare [NFS](nfs.md) and its read-only OAuth export before restoring the four
  [active Tracker claims](pvc-migration.md). Verify the new CSI directories and
  restore their access permissions. The [old Tracker PVCs](pvc-migration.md#retirement)
  are gone. If the original drive is readable, the released OAuth PV still holds
  the keys from the migration. A replacement drive needs an independent copy.
- The [MariaDB deployment script](../scripts/deploy-mariadb.sh) requires an existing
  bound PVC and stopped workloads. The [upgrade procedure](mysql.md) covers rollback
  within the same installation. Importing a backup onto a new drive requires a separate
  tested procedure.
- The [Tracker deployment script](../scripts/deploy-my-portfolio-tracker.sh) applies
  enabled CronJobs, runs migrations, declares queues and recreates consumers. During
  the initial restore, separate these steps to prevent jobs from running against
  incomplete data.

Test the full recovery on spare media in an isolated network without writing to
production or sending messages. Record the OS version, backup used, recovery time
and any missing steps. Reapplying the host configuration must preserve existing data.
