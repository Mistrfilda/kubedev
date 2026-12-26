# Custom MariaDB image and automated upgrade

Build and push the image on the MacBook, then run the upgrade directly on the
Raspberry Pi over SSH. First, copy the latest changes from this repository to the
server. Keep the downloaded SQL export off the server and retain the original
`my-mariadb:1.0` image in the registry.

Run each command from the repository root on the indicated machine. Check the
checkout paths and the build script's registry against your
[local settings](cluster.local.example.md).

## 1. Build and push on the MacBook

```bash
bash scripts/build-mariadb.sh
```

The script builds an ARM64 image from `docker/mysql/Dockerfile` and pushes
`my-mariadb:11.4.13` to the local registry. For the next upgrade, update the exact
version in both the Dockerfile and the manifest. The scripts check that they match.

## 2. Verify the storage owner on the primary Pi

Finish [primary placement](ansible.md#workload-placement) first. Use the same
checkout for both scripts and their Python helpers. This check is read-only.

```bash
sudo python3 -B scripts/check-mariadb-storage.py --require-primary
```

The local hostname must match one Ready, schedulable node and its hostname label.
Only that node may have `kubedev.io/primary=true`. The check follows
`default/mariadb-pvc` to its bound `microk8s-hostpath` PV, verifies the claim
UID in both directions and requires one hostname in the PV's required affinity.
It checks the real local path, the StatefulSet mount and the running pod's owner,
node and claim. Another pod using the same claim blocks maintenance.

On a new installation, the [claim manifest](../volumes/mariadb-pvc.yaml)
uses dynamic provisioning with the first consumer. Never reapply it to change
a bound claim. The old static `mariadb-pv` is unrelated to the running database.

## 3. Run the full upgrade on the primary Pi

```bash
sudo bash scripts/upgrade-mariadb.sh
```

The script targets the `microk8s` context and the `default` namespace. Additional
workers may be present. Run it as root on the verified storage owner so it can
copy the stopped database. It performs the following steps automatically.

1. Check the host, database and available disk space, then pull the new image before downtime begins.
2. Record the node, PV and PVC UIDs, volume name, data path, original image,
   replica counts and list of enabled CronJobs.
3. Suspend scheduled application jobs and wait for running jobs to finish.
4. Stop the application and MariaDB and verify that MariaDB shut down cleanly.
5. Save the entire data directory and its checksum in `/var/tmp/kubedev-mariadb/upgrade.*`.
6. Run `deploy-mariadb.sh` to deploy the custom 11.4.13 image using the same PVC
   with `MARIADB_AUTO_UPGRADE=1` and wait for MariaDB to start successfully.
7. Use PHP to verify database connectivity, the database version and the table count.
   Restore the original replica counts and resume only the previously enabled CronJobs.

Consumers run for 1,000 seconds, so they can take about 17 minutes to finish,
or longer if they are processing a message. The website remains available while
the script waits. The script stops if the wait exceeds 30 minutes. After the upgrade,
manually check the website, portfolio and statistics, and verify that saving changes
works as usual.

The script does not run Doctrine migrations to change the application schema.
It keeps the existing PVC and sets the bound PV's reclaim policy to `Retain`.
It deliberately keeps the backups, which also contain database accounts.
Only root can access the backup directory. Keep its contents out of Git and chat.

## Failure and rollback

On failure, the script prints the current phase, the directory containing the saved
state and the exact rollback command. The application or jobs may remain suspended.
Before starting another upgrade, run the rollback command from the output.
For example, the command may look like this.

```bash
sudo bash scripts/upgrade-mariadb.sh rollback /var/tmp/kubedev-mariadb/upgrade.ABCDEFGH
```

Replace the example directory with the actual path from the output. The script
rechecks the saved identities before stopping workloads and before restoring
files. A missing database pod is allowed during recovery only when storage
ownership is still conclusive. If an older run lacks `node-uid` or `pv-uid`,
automatic rollback stops. Preserve that run and verify the original host, data
and backup manually. Do not populate missing IDs from a replacement cluster.

You can also roll back after a successful upgrade. If deployment of the new version
has yet to begin, rollback simply resumes normal operation. If deployment has
already started, rollback verifies the archive, stops writes, restores the full
data backup and original image, then returns the application and jobs to their
previous state. **Restoring the backup discards all writes made since the backup.**
The script keeps the new version's data directory alongside the original path with
a `.failed.*` suffix. If recovery fails, you can repeat the same command.
The backup remains intact.

If you interrupt the process or lose your SSH connection, locate the run directory
with `sudo ls -lt /var/tmp/kubedev-mariadb`. The `phase` and `result` files record
the run's status. The script refuses to start another upgrade while a previous run
remains unfinished.

The main upgrade script calls `deploy-mariadb.sh` for the deployment step during
a routine upgrade. The user runs the build, push and operational commands.

## Script checks

```bash
python3 tools/test-mariadb-upgrade.py
```

The tests use isolated temporary files and simulated MicroK8s commands.
They never connect to the cluster, build images or publish anything.

## References

- [Upgrading between major versions](https://mariadb.com/docs/server/server-management/install-and-upgrade-mariadb/upgrading/platform-specific-upgrade-guides/upgrading-on-linux/upgrading-between-major-mariadb-versions)
- [Automatic upgrades and image environment variables](https://mariadb.com/docs/server/server-management/automated-mariadb-deployment-and-administration/docker-and-mariadb/mariadb-server-docker-official-image-environment-variables)
- [Suspending CronJobs](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/#schedule-suspension)
- [MicroK8s registry](https://canonical.com/microk8s/docs/registry-built-in)
