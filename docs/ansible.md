# Ansible plan for the primary Pi and additional MicroK8s workers

The [cluster](cluster.md) has one primary and a [worker](worker.md).
Ansible prepares the hosts. Kubernetes manifests and release scripts continue
to manage applications.

## Roadmap

### 0. Prepare a clean Pi for Ansible

- [x] Document [first boot and SSH access](#first-boot-and-ssh-access), including replacement on a reused address.
- [x] Add a read-only check for non-interactive SSH, Python and APT before running Ansible.
- [ ] Rehearse on spare media with a separate address. Confirm the hostname, then run the base preview on the test primary.

### 1. Prepare the primary Pi with Ansible

- [x] Document the [host, storage bindings and scheduled tasks](cluster.md).
- [x] Add an [example inventory](../ansible/inventory.example.yml) and [test](../tools/test-ansible.py) one to three Pis offline.
- [x] Implement the [read-only audit](../ansible/audit.yml) and compare the primary with the documented baseline.
- [x] Define [host packages](../ansible/group_vars/pi_cluster.yml) and [preview installation](#run-from-the-mac) on the current Pi.
- [x] Add [time zone, NTP and memory cgroups](#apply-base-settings) to `pi_base`. Test with fixtures and preview on the current Pi.
- [x] Automate [MicroK8s installation, user access and registry configuration](#prepare-microk8s). Test with a simulated snap daemon and preview on the current Pi.
- [x] Automate [primary add-ons](#prepare-primary-add-ons). Simulate an interrupted run and verify the current Pi without changes.
- [x] Automate the [primary checkout and private downloader](#prepare-host-maintenance). Check existing schedules and gate new jobs separately.
- [x] Combine primary setup and the final audit in [site.yml](#prepare-the-primary) with a manual reboot checkpoint.
- [ ] Rehearse installation on a clean Pi. Check the Ready node and test an uncached ARM64 pull once the registry is available.
- [ ] Rehearse restoring maintenance files and enabling jobs after data recovery with isolated test data and endpoints.
- [ ] Rehearse on isolated spare media. Reboot, verify MicroK8s and repeat with zero changes.

### 2. Test NFS on the primary

- [x] Prepare the [dedicated NFS export and CSI driver](nfs.md), a non-default `nfs-shared` StorageClass and an isolated test PVC. Preview on the primary.
- [x] Install the server, client, driver and StorageClass. Repeat the preview and verify existing bindings and the default class.
- [x] Run the [two-pod test](../storage/nfs-smoke.yaml) on the primary and verify data across the mounts.
- [x] Remove the [test resources](nfs.md#inspect-the-results), including the retained PV and marker directory. Verify all other PVC bindings.
- [x] Configure the [read-only OAuth export and prebound PV](nfs.md#prepare-the-oauth-export) and verify that repeat previews show zero changes.

### 3. Add a worker

- [x] Verify MariaDB volume ownership on the primary and simulate upgrade and rollback with two nodes.
- [x] Apply [workload placement](#workload-placement) on the primary. Verify the four local disks, registry and all Tracker job templates.
- [x] Move [Traefik](ingress.md) to a dedicated MetalLB address and enable the Wi-Fi workaround on the primary.
- [x] Point [local DNS](ingress.md#verify-from-the-lan) at the dedicated address. Verify the gateway, controller and primary resolve it.
- [x] Retire the temporary Traefik alias and verify fresh sensor traffic and Uptime Kuma monitors.
- [x] Run the [read-only preflight](worker.md#before-the-worker-arrives) on the current primary.
- [x] Implement [worker preparation and worker-only enrollment](worker.md#preview-and-join), membership checks and the [isolated workload test](worker-test.md).
- [x] Complete the [network checks](#before-admitting-the-first-worker) with the second Pi. Join it and verify that a repeat run skips enrollment.
- [x] Test the registry, DNS and Gotenberg across nodes. Verify sustained pod connectivity after excluding Calico interfaces from NetworkManager.
- [ ] [Retire the worker](#joining-testing-and-removing-a-worker) and rehearse a rejoin.

### 4. Verify shared storage across nodes

- [x] Implement worker NFS client setup, [export authorization and a separate scheduling opt-in](worker.md#verify-nfs-separately).
- [x] Test a disposable `ReadWriteMany` claim across two real nodes with the application's user and group IDs. Verify cross-node reads, writes and the read-only OAuth mount.

### 5. Move selected Tracker jobs

- [x] Keep all four original PVCs through migration and the next release. Verify the Nginx archive off the Pi and the local PHP and Puppeteer archive on the primary.
- [ ] Store and verify independent recovery copies of PHP logs, Puppeteer data and OAuth keys off the primary.
- [x] Switch PHP, Morris and all 17 job templates to the shared PHP log claim. Retain the previous schedule states.
- [x] Move [Nginx logs](pvc-migration.md#nginx-logs) to their own NFS claim. Verify the off-device archive, original log data and new writes.
- [x] Move Puppeteer files to their own NFS claim for PHP and 15 job templates using the [PVC migration plan](pvc-migration.md).
- [x] Verify [OAuth permissions](pvc-migration.md#oauth-permissions) on the current PHP pod.
- [x] Copy the existing OAuth keys on the primary and verify read-only access from PHP and the non-root init container.
- [x] Verify a new OAuth sign-in and authenticated dashboard access without logging credentials.
- [ ] Confirm renewal of a session issued before migration, if one is still available.
- [x] [Retire the four original PVCs](pvc-migration.md#retirement). Preserve the released OAuth PV and verify all eight remaining bindings.
- [x] Run a single price scraper on the worker and confirm the import. The first run imported only part of the batch during a pod network outage.
- [x] Verify a complete price import after the [worker network fix](worker.md#verify-membership-and-network-access). The retry imported all six missing prices without duplicating the first five.
- [x] Verify [monitoring and Harvest](worker.md#move-selected-tracker-jobs) on the worker. Both scheduled jobs completed on 30 December 2026 without restarts. Harvest finished the download and goal update.
- [ ] After both checks, verify the first [full data import](worker.md#verify-the-full-data-import) on the worker.
- [ ] Verify the first scheduled [dividend download and record processing](worker.md#verify-the-dividend-import) on the worker.

### 6. Automate backups and rehearse recovery

- [ ] Schedule and monitor off-host backups of the [recovery essentials](raspberry-pi-recovery.md#what-to-store-off-the-pi), including required NFS files.
- [ ] Restore to an isolated Pi from those copies. Verify data and sign-in before resuming jobs. Record recovery time.

### 7. Evaluate high availability

- [ ] If needed, test [three voting control-plane nodes](https://canonical.com/microk8s/docs/high-availability) with one node offline.
- [ ] Evaluate replicated storage and registry availability separately. NFS on the primary still depends on that Pi and its drive.

## What a second Pi would do

Start with one control plane that also runs applications, and add one worker. The Mac
runs Ansible over SSH. It can be offline between runs. MicroK8s schedules pods and
provides networking between the two Pis.

| Machine | Responsibility | If it goes offline |
|---|---|---|
| Mac | Inventory, playbooks, application image builds | Running services continue. Administration and builds wait. |
| Primary Pi | Kubernetes API, scheduler, datastore, local volumes, registry and host maintenance | Cluster management and scheduling stop. Local data and registry become unavailable. A worker cannot take over these duties. |
| Worker Pi | Extra CPU and memory for selected pods | Work on the worker can be interrupted. A replacement pod needs a compatible node with spare capacity and access to its image and data. |

Use the [MicroK8s worker-only join](https://canonical.com/microk8s/docs/clustering)
for the second Pi. An ordinary join can add another control plane. If the goal later
becomes [high availability](https://canonical.com/microk8s/docs/high-availability),
plan for at least three control-plane nodes with three voting datastore members.
One primary plus two workers still has a single control plane. Replicating Kubernetes
metadata leaves application storage and the registry as separate recovery problems.

For the first experiment, run an isolated copy of Gotenberg on the new Pi and render a
test page from a client on the primary. This exercises scheduling, container images,
DNS and cross-node traffic without moving production data.

## Which workloads can move?

Only two of the eight application Deployments and StatefulSets run without persistent
claims. All eight currently request one replica. The [storage inventory](cluster.md#data-storage)
recorded eight bound volumes on the original NVMe.
[MicroK8s hostpath volumes](https://canonical.com/microk8s/docs/addon-hostpath-storage)
belong to one node. Adding a worker neither copies those directories nor redistributes
the running pods. Recheck the live bindings and node affinity before changing placement.

| Workload | Constraint in this repository | First two-node policy |
|---|---|---|
| [Gotenberg](../deployment/gotenberg-deployment.yaml) | Temporary `emptyDir`, HTTP health probes, no PVC | Prefer a MicroK8s worker. Keep the primary eligible and [verify rendering](gotenberg.md) from Tracker. |
| [Valkey](valkey.md) | No PVC, but one in-memory instance holds both sessions and cache | Keep on the primary initially. Changing its pod template can restart it and log users out. |
| [Tracker PHP](../deployment/my-portfolio-tracker-php-deployment.yaml), Nginx and Morris | All use NFS. PHP alone needs the separate read-only OAuth export. | Keep on the primary until the worker has access to each required export and passes permission tests. |
| [Scheduled jobs](../cronjobs/my-portfolio-tracker-cronjobs.yaml) and [consumers](../cronjobs/my-portfolio-tracker-queues-consumers.yaml) | All 17 CronJobs mount the log PVC. Fifteen also mount the browser files PVC. | Verify monitoring and Harvest first, then check the full data and dividend imports at their scheduled times. Keep consumers and other jobs on the primary. |
| MariaDB, RabbitMQ, Uptime Kuma and registry | Each has its own local data. RabbitMQ's StatefulSet creates its claim from a template. | Keep on the primary. Verify backups and restore procedures before considering storage changes. |

Before moving work, measure CPU, memory and disk pressure. Unconstrained pods
can run on a newly joined worker. Keep the Tracker label off the worker until
storage access and local workload placement checks pass.

## Workload placement

After `site.yml` has prepared the primary, verify the registry and
[install or verify Traefik with Helm](../helm/traefik/README.md). Run the
separate [placement play](../ansible/placement.yml) **before** deploying
applications or admitting a worker. Preview from the Mac, check the selected
inventory and apply to the primary alias only.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/placement.yml --check
ansible-playbook -i "$inventory" ansible/placement.yml -e pi_prepare_placement=pi_a
ansible-playbook -i "$inventory" ansible/placement.yml --check
```

The play checks node identity, the default storage class and existing hostpath
bindings before labeling the primary. It pins the registry Deployment to the
primary and restricts the single default MicroK8s `L2Advertisement` to nodes
labeled `kubedev.io/primary=true`. The first registry patch restarts the
registry. The play rejects extra pools, extra advertisements and unexpected
advertisement settings. Repeat the preview after an add-on change. Expect
`changed=0` once configured.

| Node label | Eligible workloads | Who may receive it |
|---|---|---|
| `kubedev.io/primary=true` | MariaDB, RabbitMQ, Uptime Kuma, registry and Valkey | Only the verified primary |
| `kubedev.io/tracker-nfs=true` | PHP, Nginx, Morris and all 17 Tracker CronJobs | The primary and explicitly enabled workers with verified NFS access |
| `kubedev.io/tracker-nfs=jobs` | Only `php-monitoring-push-monitors`, `php-harvest-download`, `php-download-all-data` and `php-download-dividends` | A verified worker with [limited scheduling enabled](worker.md#move-selected-tracker-jobs) |

The [deployment checks](../scripts/check-placement.py) reject a second primary or
a Tracker worker without matching NFS verification. Update the primary checkout
and complete [worker storage checks](worker.md#verify-nfs-separately) before
opting into scheduling. The label alone grants no storage access. Gotenberg
uses a soft preference for the MicroK8s worker role and needs no NFS label.
Keep the NFS server and host cron jobs on the primary.

Application manifests own their pod selectors. Changing an existing selector
replaces pods. Schedule a maintenance window, preserve the original schedule states,
pause enabled jobs and drain consumers before restarting database dependencies.
A Valkey restart clears sessions. Avoid applying an entire workload manifest to
change only a selector, especially for MariaDB. Verify readiness, application
connectivity and volume identities before restoring the original schedules.

On 26 December 2026 the single-node cluster passed those checks after the selector
rollout. All eight PVCs kept their bindings. The four local PVs require the
primary hostname. The four NFS claims, read-only OAuth mount, 13 enabled schedules
and four suspended schedules were preserved. Cross-node scheduling remains untested.

## First boot and SSH access

Follow these steps once for a **new OS installation** on a primary or worker.
For the running primary, skip to [Run from the Mac](#run-from-the-mac).
Before replacing a board or disk, [preserve any readable data](raspberry-pi-recovery.md#recovery-steps).

1. Write a 64-bit Debian-based image to spare media. Set a unique short hostname,
   an account with sudo access and a stable LAN address. For rehearsals use an isolated
   network and a separate inventory. Disconnect the original before reusing its address.
2. In [Raspberry Pi Imager](https://www.raspberrypi.com/documentation/computers/imager.html)
   choose **Remote Access → Enable SSH → Use public key authentication** if the image
   supports customization. Select the Mac user's **public** key (`.pub`). Otherwise
   install it in the account's `~/.ssh/authorized_keys` from the Pi console and enable SSH.
   The same user key can authorize access to multiple Pis. Keep the private key on the Mac.
3. Check the Pi's own [SSH host key fingerprint](https://man.openbsd.org/ssh#VERIFYING_HOST_KEYS)
   on the local console with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
   Set `PI_USER` and `PI_IP` on the Mac using the [local settings](cluster.local.example.md).
   Connect with `ssh "${PI_USER:?}@${PI_IP:?}"`. Compare the displayed ED25519 fingerprint
   before accepting it. If the address was reused and SSH reports a changed key, verify
   the replacement independently before removing the stale entry with
   `ssh-keygen -R "${PI_IP:?}"`. Reconnect and verify the new fingerprint. Keep host key checking enabled.
4. Exit the session. From the Mac, check the same account and address without a password prompt.
   If the key has a passphrase, unlock it in the Mac's SSH agent first.

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "${PI_USER:?}@${PI_IP:?}" '
  hostname -s &&
  dpkg --print-architecture &&
  /usr/bin/python3 -I -B -c "import apt, apt_pkg" &&
  echo "Python and APT bindings available"
'
```

Expect the intended short hostname, `arm64` and the success message. If Python or
its APT bindings are missing, install `python3` and `python3-apt` on the new OS.
Repeat the check, then [prepare the private inventory](#inventory-and-ownership).
Before the first base preview, refresh package indexes with
[Ansible](#update-debian-packages) or `sudo apt-get update` on the Pi.
For a worker, run `sudo apt-get update` directly on the new Pi. Then follow the
[worker guide](worker.md#prepare-the-os-and-inventory).

## Inventory and ownership

Use one [Ansible inventory](https://docs.ansible.com/projects/ansible/latest/inventory_guide/intro_inventory.html)
with exactly one `primary` and zero or more `workers`. Keep the actual inventory outside
the public checkout and the Tracker version updater's recursive edits. Back it up privately.
The [example](../ansible/inventory.example.yml) is for offline validation. To start on
a new Mac, copy it once from the repository root.

```bash
mkdir -p "$HOME/.config/kubedev"
cp -n ansible/inventory.example.yml "$HOME/.config/kubedev/inventory.yml"
chmod 600 "$HOME/.config/kubedev/inventory.yml"
```

In the private copy replace the example values using the [local settings](cluster.local.example.md).
Set the SSH host and user, short hostname matching the Kubernetes node, absolute
checkout path and expected MicroK8s context. For MicroK8s setup, set
`all.children.pi_cluster.vars.pi_registry` to the trusted LAN registry's `host:port`
without a URL scheme. In the same group, set `pi_metallb_ip` to the single IPv4 address
reserved for Traefik outside DHCP and separate from all node addresses.
See the [example inventory](../ansible/inventory.example.yml)
for placement. Use an isolated registry for rehearsals. Verify the SSH host key separately.
For [host maintenance](#prepare-host-maintenance), set `kubedev_repository` to the public
GitHub HTTPS clone URL ending in `/kubedev.git` and `pi_vps_downloader` to the absolute
script path on the primary. Its parent directory must be the VPS backup directory,
separate from `kubedev_checkout`. Keep credentials, tokens and key material outside
the inventory. The playbooks never load the Markdown notes. Leave `workers.hosts`
empty until there is another Pi.
For a second Pi, use the [worker inventory example](worker.md#prepare-the-os-and-inventory).
The worker plays require stable private IPv4 addresses for both SSH targets and
the primary's IPv4 address with port 32000 for `pi_registry`.

### Run from the Mac

Use `ansible-core` 2.19 or newer (tested with 2.22.1). Run these commands from the
repository root. The [validation play](../ansible/validate.yml) checks group membership,
unique node names and addresses, and required fields locally. The remote plays repeat
this validation before connecting. The worker plays also check the primary
before accessing the selected worker. Leave out `--limit` so the local play
runs. For a rehearsal, substitute the separate test inventory path below.
Check the primary's address in the selected file before any remote command.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/validate.yml
```

### Prepare the primary

After [first boot and SSH setup](#first-boot-and-ssh-access), use
[`site.yml`](../ansible/site.yml) to prepare the primary. It validates the settings
for all stages, including `pi_registry`, `pi_metallb_ip`, `kubedev_repository` and
`pi_vps_downloader`. Run the preview first.

```bash
ansible-playbook -i "$inventory" ansible/site.yml --check
```

On a clean Pi the preview stops when a later stage needs software or settings that
would only be present after applying changes. Review the stopping point and the
remaining stages before proceeding.

1. [Base setup](#apply-base-settings) installs packages and configures console boot, optional services, time and memory cgroups.
2. [MicroK8s setup](#prepare-microk8s) installs a missing snap, grants the SSH user cluster administration and configures registry access.
3. [Primary add-ons](#prepare-primary-add-ons) enable missing components, including the registry, Helm 3 and MetalLB. Check the reserved address first.
4. [Host maintenance](#prepare-host-maintenance) prepares the checkout and private downloader. Existing cron jobs remain active and will use the installed files.
5. The [audit](#check-individual-stages) checks the host and running cluster. Keep its output private.

**Apply after review.** Replace `pi_a` with the intended primary alias. Use
`pi_prepare_primary` alone, without any individual stage switches. Append
`--ask-become-pass` if sudo requires a password.

```bash
ansible-playbook -i "$inventory" ansible/site.yml -e pi_prepare_primary=pi_a
```

If boot parameters change, the playbook stops before installing MicroK8s. Reboot
manually, wait for SSH and rerun the same command. After completion, repeat the
preview and look for a completed audit and `changed=0`. On the primary, follow
the [manual Traefik Helm procedure](../helm/traefik/README.md). Then run
[placement](#workload-placement) separately to restrict MetalLB announcements
and pin the registry before restoring applications. The playbook never reboots
the Pi, deploys applications or enables new cron jobs. Keep job activation and
retention separate. A full installation on clean media still needs a rehearsal.

### Check individual stages

**Running primary.** The [audit](../ansible/audit.yml) expects an existing checkout and
working MicroK8s access for the SSH user. It verifies the host, context, namespace, node readiness and, for IPv4 targets,
the node address. Compare the report with the [cluster overview](cluster.md).
It checks the cron service without reading the user's crontab. Keep the report private.

```bash
ansible-playbook -i "$inventory" ansible/audit.yml --check
```

**Base preview.** On a clean OS, run this after [first boot](#first-boot-and-ssh-access)
and inventory validation. It also works on the running primary. The [playbook](../ansible/bootstrap.yml)
checks packages, console boot, optional services, time settings and memory cgroups
without sudo or a reboot. It requires
`python3-apt`, current APT indexes, a time provider recognized by `timedatectl`,
cgroups v2 and the Pi's VFAT partition mounted at `/boot/firmware`.

```bash
ansible-playbook -i "$inventory" ansible/bootstrap.yml --check
```

### Update Debian packages

Use the standalone [APT play](../ansible/apt.yml) for routine OS updates on the
primary. It checks the inventory and Pi identity. It works independently of
MicroK8s, the checkout on the Pi and `site.yml`. Run from the Mac with the
[private inventory](#run-from-the-mac). Substitute the primary alias for `pi_a`
and add `--ask-become-pass` if sudo requires a password.

**Preview only.** This runs an unprivileged simulation using existing indexes.
The list in `pending_packages` may be stale. In this preview, `changed=1` means
APT has work pending. The play installs nothing.

```bash
ansible-playbook -i "$inventory" ansible/apt.yml --check
```

**Refresh and preview.** This runs `apt-get update` and simulates the upgrade
using the refreshed indexes. Only the indexes change. A failed refresh stops the play.

```bash
ansible-playbook -i "$inventory" ansible/apt.yml -e pi_update_cache=pi_a
```

**Refresh and upgrade.** Use a maintenance window. This repeats the refresh,
so available versions may have changed since the preview. If APT reports pending
work, the play runs [`apt-get upgrade`](https://manpages.debian.org/trixie/apt/apt-get.8.en.html)
noninteractively and [keeps locally modified dpkg configuration files](https://manpages.debian.org/trixie/dpkg/dpkg.1.en.html).
APT holds back upgrades requiring new packages or removals. Package scripts may
restart services, including SSH.

```bash
ansible-playbook -i "$inventory" ansible/apt.yml -e pi_upgrade_packages=pi_a
```

The play never runs `dist-upgrade`, `autoremove`, a Snap refresh or a reboot.
It reports an existing `/run/reboot-required` marker. On a running cluster, check
the [audit](#check-individual-stages) before and after maintenance and verify
affected services. If SSH drops, inspect package state before retrying.
Handle [MicroK8s updates](k8s-update.md) separately.

### Apply base settings

**These commands change the selected primary.** After reviewing the preview on
a replacement Pi, choose one command and substitute its inventory alias for `pi_a`.
If sudo requires a password, append
[`--ask-become-pass`](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_privilege_escalation.html).

**Packages only.** Install missing packages and dependencies. This may start services.
Use the same alias option with `--check` to preview only the package task.

```bash
ansible-playbook -i "$inventory" ansible/bootstrap.yml -e pi_install_packages=pi_a
```

**Full base setup.** Install packages, set the [configured time zone](../ansible/group_vars/pi_cluster.yml)
and enable the existing [time synchronization service](https://manpages.debian.org/bookworm/systemd/timedatectl.1.en.html)
if needed. The role waits for synchronization before editing the boot file. On timeout,
check connectivity and the NTP provider. Review cron schedules after a time zone change.

The same role prepares both primary and worker Pis for [headless operation](../ansible/README.md#run-the-pis-as-headless-servers).
It stops and masks the listed desktop and peripheral units if installed, including
WayVNC. Use SSH for the apply. On a running cluster, use the separate
[headless play](../ansible/headless.yml) to change just these settings.

```bash
ansible-playbook -i "$inventory" ansible/bootstrap.yml -e pi_configure_base=pi_a
```

The [boot check](../ansible/roles/pi_base/tasks/inspect_cmdline.yml) expects a single
kernel line with one root device. It stops on conflicting memory options. When a flag
is missing, Ansible backs up `/boot/firmware/cmdline.txt` alongside the original and
appends only the missing `cgroup_enable=memory` or `cgroup_memory=1` parameters.
Keep that backup until the next successful boot. If the new configuration fails
to boot, restore the original file from the backup using a separate machine.

Ansible never reboots the Pi. After a boot file change, **reboot manually** during
a maintenance window. Repeat the base preview. Expect `changed=0`, `NTPSynchronized=yes`
and an active memory controller. Saved flags alone cannot confirm the running kernel
has [memory cgroups](https://canonical.com/microk8s/docs/install-raspberry-pi).
Continue with MicroK8s once the clock is synchronized and the memory controller is active.

**First run, 26 December 2026.** The current primary passed the audit. MicroK8s
1.36.2 was Ready, all eight bound volumes used local hostpath storage, the three
static volumes were available, the clock was synchronized and cron was active.
The base preview reported zero changes and an active memory controller.
Installation on fresh media remains untested.

### Prepare MicroK8s

Run the [MicroK8s play](../ansible/microk8s.yml) separately from the OS setup.
It requires a working snap daemon, Python 3.11+ on the Pi, a synchronized clock
and an active memory controller. Confirm the selected host, user and private registry.

```bash
ansible-playbook -i "$inventory" ansible/microk8s.yml --check
```

- The [MicroK8s role](../ansible/roles/microk8s/tasks/snap.yml) queries the local
  snap daemon for **all** revisions. On an empty Pi it previews an installation.
  Access and registry checks wait until the snap exists.
- On a clean primary or worker the role writes a [launch configuration](https://canonical.com/microk8s/docs/add-launch-config)
  to `/var/snap/microk8s/common/.microk8s.yaml` before installing the snap.
  It sets `extraKubeProxyArgs` to use `--proxy-mode=nftables` and keeps the
  [MicroK8s 1.37 DNS defaults](../ansible/roles/microk8s/tasks/snap.yml).
  Existing snap data or a higher-priority launch file in `/etc/microk8s.yaml`
  or `/root/snap/microk8s/common/.microk8s.yaml` blocks a fresh installation.
- On the existing Pi, the play expects an active classic snap on the configured
  `1.37/stable` channel. It tolerates older inactive revisions. A disabled installation,
  a different channel or release, or leftover data without a snap stops the play.
  After startup the [proxy check](../ansible/roles/microk8s/tasks/proxy.yml) requires
  the local kube-proxy to report `nftables`. It leaves existing settings untouched.
  Handle [upgrades](k8s-update.md) separately. Snap's automatic refresh policy stays in effect.
- The [registry client](../ansible/roles/registry_client/tasks/main.yml) uses
  [containerd's per-registry configuration](https://canonical.com/microk8s/docs/registry-private).
  It trusts the specified HTTP endpoint for pulls and tag resolution on the private LAN.
  It preserves equivalent TOML and stops on custom settings. This checks local configuration
  only. It does not enable the registry add-on, transfer images or test an image pull.

**Apply only after reviewing the preview.** Replace `pi_a` with the intended primary
alias. This command can install MicroK8s and **grant the SSH user cluster administration**
through the [microk8s group](https://canonical.com/microk8s/docs/getting-started).
It creates a missing `~/.kube` directory, reconnects after a group change, checks the
expected node is Ready and creates missing registry settings. Append `--ask-become-pass`
if sudo needs a password.

```bash
ansible-playbook -i "$inventory" ansible/microk8s.yml -e pi_install_microk8s=pi_a
```

If a later check fails, earlier changes such as group membership remain in place.
Inspect the failure and rerun the preview before retrying. The play never refreshes,
resets or restarts an existing cluster. Repeat the preview after a successful run.
Expect `changed=0` and successful readiness and registry checks.

### Prepare primary add-ons

Run [primary.yml](../ansible/primary.yml) from the Mac once MicroK8s is Ready.
It checks the snap channel, context, namespace and node before reading cluster resources.
It can run before the repository has been cloned onto a replacement Pi.

```bash
ansible-playbook -i "$inventory" ansible/primary.yml --check
```

Review `missing_addons` and the Traefik message. The [role](../ansible/roles/primary/tasks/addons.yml)
plans DNS, hostpath storage, Helm 3, metrics-server, the [built-in registry](https://canonical.com/microk8s/docs/registry-built-in)
and MetalLB. It leaves the community repository and Traefik installation alone.
Keep the [core ingress add-on](https://canonical.com/microk8s/docs/addon-ingress)
disabled to avoid a second controller. The play stops if core ingress is active.

For both new and existing clusters, `primary.yml` and `site.yml` require
a dedicated private IPv4 address outside DHCP and separate from every node.
Check reservations and static assignments on the router. Ansible cannot detect
all LAN devices. The single [MetalLB pool](https://canonical.com/microk8s/docs/addon-metallb)
must match `pi_metallb_ip`. Once installed, the Traefik Service must use that address without
`spec.externalIPs` or the transition label.

For [intermittent ARP failures on Wi-Fi](ingress.md#optional-wi-fi-workaround),
set `pi_metallb_wifi_interface` only on the affected primary in the private
inventory. Both `primary.yml` and `site.yml` then restore promiscuous mode and
the NetworkManager dispatcher. Use `ingress-wifi.yml` for the standalone change.

**Apply after reviewing the preview.** Replace `pi_a` with the selected primary alias.
This can allocate a registry volume, expose the HTTP registry on port 32000
and configure the MetalLB address pool.

```bash
ansible-playbook -i "$inventory" ansible/primary.yml -e pi_enable_addons=pi_a
```

The play enables missing add-ons individually and refreshes the catalog after each change.
It never disables add-ons, replaces a PVC, edits an existing pool or deploys Tracker.
If a step fails, inspect the partial state and preview again. Resolve any conflict before retrying.
The [verification tasks](../ansible/roles/primary/tasks/verify.yml) check workload readiness,
the storage provisioner, the registry claim and port. For an existing Traefik release,
the role also checks Helm ownership, the IngressClass, Deployment and Service address.
Repeat the preview and expect `missing_addons: []` and `changed=0`.

On a clean primary, [install Traefik with Helm](../helm/traefik/README.md) in the
`traefik` namespace. Confirm the [Service address and class](traefik.md#trace-a-request), then run
[placement](#workload-placement) and verify image pulls before
[restoring applications](raspberry-pi-recovery.md#recovery-steps). Check
[DNS and HTTP from the LAN](ingress.md#verify-from-the-lan) once Tracker is ready.

### Retire Kubernetes Dashboard

This procedure applies to an older core catalog that still lists Dashboard.
Skip it on the current catalog, which no longer ships that add-on.

The primary setup keeps metrics-server for `kubectl top` and leaves any existing
Kubernetes Dashboard installation alone. Before retiring Dashboard, remove its
monitor and any direct status page links in the Uptime Kuma UI. Remove the same
entries from the private YAML to prevent recreation during a restore.
The [Kuma play](uptime-kuma.md#edit-and-apply) does not delete omitted monitors.
Verify that Kuma has stopped checking the endpoint and run its preview.

Preview the [standalone play](../ansible/disable-dashboard.yml), then use the exact
primary alias to remove Dashboard, its NodePort Service and its metrics scraper.
The play stops if the MicroK8s disable hook would also delete legacy monitoring
resources. Check those resources separately before continuing.

```bash
ansible-playbook -i "$inventory" ansible/disable-dashboard.yml --check
ansible-playbook -i "$inventory" ansible/disable-dashboard.yml -e pi_disable_dashboard=pi_a
ansible-playbook -i "$inventory" ansible/disable-dashboard.yml --check
```

Expect `changed=0` on the last preview. Verify `/snap/bin/microk8s kubectl top nodes`
on the primary and confirm both nodes still report usage.

### Prepare host maintenance

The [maintenance play](../ansible/maintenance.yml) targets the primary's deployment
account. It can prepare files before MicroK8s is ready. It never runs the three scripts.

**Private copy on the Mac.** Keep the actual downloader in
`~/.config/kubedev/private-scripts/download-vps-backups.sh` and back it up privately.
The Tracker version updater can rewrite regular files even when Git ignores them.
Keep only a file symlink in the ignored directory. On a replacement Mac, restore the
private file first, then run these commands once from the repository root.

```bash
source_file="$HOME/.config/kubedev/private-scripts/download-vps-backups.sh"
chmod 700 "$HOME/.config/kubedev/private-scripts" "$source_file"
mkdir -p -m 700 ansible/private-scripts
target=ansible/private-scripts/download-vps-backups.sh
test -s "$source_file" && git check-ignore -q "$target" && ln -s "$source_file" "$target"
```

**Preview from the Mac.** Use the [private inventory](#run-from-the-mac).

```bash
ansible-playbook -i "$inventory" ansible/maintenance.yml --check
```

The preview reports each [host schedule](cluster.md#scheduled-tasks-on-the-pi) as
`active`, `missing` or `conflict`. Matching entries stay in place. Resolve duplicate,
disabled or customized entries manually. Remove stale schedules before restoring
missing scripts so cron cannot start them prematurely. Save any entries privately.

**Prepare files only.** Replace `pi_a` with the primary alias. Add `--ask-become-pass`
if creating missing directories requires a sudo password.

```bash
ansible-playbook -i "$inventory" ansible/maintenance.yml -e pi_prepare_maintenance=pi_a
```

This clones a missing checkout and preserves an existing one, including local edits.
It copies only the linked downloader as a regular file with mode `0700` and suppresses
logs and diffs for the copy. A missing local file leaves the remote downloader in place.
Existing cron entries remain active and will use the installed file on the next run.
Repeat the preview and check for `changed=0`.

**Activate jobs after [recovery](raspberry-pi-recovery.md#recovery-steps).** Verify
the application, backup destination and access to the intended VPS first. Use isolated
endpoints for a rehearsal. Activation checks the running cluster, time zone, cron
service, remote downloader and tracked maintenance scripts. Resolve local changes
to those scripts before enabling jobs. Preview each command with `--check` first.

The following command schedules monitoring every five minutes and daily downloads at 03:00.

```bash
ansible-playbook -i "$inventory" ansible/maintenance.yml -e pi_enable_jobs=pi_a
```

**Schedule deletion separately.** Verify a fresh successful download and review
the [retention dry run](cleanup.md#database-backups) for the actual backup directory.
Ansible checks that downloads are scheduled. Only the operator can confirm that a
valid backup arrived. Once verified, enable daily retention at 04:00.

```bash
ansible-playbook -i "$inventory" ansible/maintenance.yml -e pi_enable_retention=pi_a
```

### Worker playbooks

Follow the [worker guide](worker.md) for the commands in order.

| Playbook under `ansible/` | Scope and responsibilities | Completion check |
|---|---|---|
| [worker-preflight.yml](../ansible/worker-preflight.yml) | Check the primary before a worker is available. | Placement, storage, ingress and network checks pass. |
| [worker.yml](../ansible/worker.yml) | Prepare the OS, NFS client, snap and registry client. Join one clean Pi as a worker. | Ready worker. A repeat run skips the join. |
| [worker-verify.yml](../ansible/worker-verify.yml) | Match the primary's membership record against the worker over SSH. | The role, boot ID and IP match. |
| [worker-test.yml](../ansible/worker-test.yml) | Run an isolated image pull and PDF conversion. | Test namespace removed after success. |
| [worker-nfs.yml](../ansible/worker-nfs.yml) | Extend managed exports and test access. Scheduling is a separate choice. | Verified node UID and IP recorded after successful cleanup. |

Run cluster-wide changes in a play targeting the singleton primary group. For worker
changes use one host at a time and [delegate](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_delegation.html)
only the required cluster operations to the primary. Never infer permission to create
a new cluster from a failed API request. Removing a machine from inventory must not
cause an automatic drain, reset or deletion.

## What to configure

### Every Pi

- Start with a bootable 64-bit OS, an SSH account, a verified host key, administrative
  access and Python 3. Give each machine a unique hostname and stable LAN address.
  Prefer wired Ethernet. Check DNS, available disk, cooling
  and power under load. Preserve the boot disk parameters when enabling
  [memory cgroups](https://canonical.com/microk8s/docs/install-raspberry-pi).
- Check time synchronization, install snapd and the tools needed by each role.
  Keep the host backup, monitoring and release tools on the primary.
  Match the primary's verified MicroK8s release series and channel on new nodes.
  The [target channel](k8s-update.md) is `1.37/stable`. Compare
  installed revisions before joining. Keep [version upgrades](https://canonical.com/microk8s/docs/upgrading)
  separate from normal convergence. Track automatic snap refreshes.
- Use `/snap/bin/microk8s` in non-interactive tasks. Restart services only on relevant
  configuration changes. After reboot, wait for SSH and verify the effective settings.
- Configure the [registry client](https://canonical.com/microk8s/docs/registry-private)
  on each node for the exact LAN registry endpoint. Test an uncached ARM64 image.
  The existing HTTP registry requires explicit trust. Limit access to the intended network.

### Primary only

- On the **existing host**, start with inspection. Record cluster identity, storage class,
  active add-ons, current versions, actual PV bindings and maintenance state. Review
  differences before adopting settings. Preserve the existing cluster, certificates,
  data, checkout changes and active schedules.
- On a **replacement host**, follow the [recovery checklist](raspberry-pi-recovery.md).
  Prepare the primary before admitting workers. Restore the required add-ons and
  configuration for DNS, hostpath storage, local registry, metrics-server, Helm 3
  and MetalLB. Install [Traefik manually](../helm/traefik/README.md) before
  [placement](#workload-placement). Verify each dependency before restoring
  images and data. Keep application writers and scheduled jobs stopped until the
  data checks pass. Re-establish worker membership explicitly if cluster identity changes.
- Maintain one checkout for deployments and one copy of each [host cron task](cluster.md#scheduled-tasks-on-the-pi).
  The VPS downloader is outside Git. Supply it privately. Keep [registry cleanup](cleanup.md)
  manual and verify it protects tags used only by workers. Run [MariaDB maintenance](mysql.md)
  on the host that owns its data.

### Before admitting the first worker

1. **Verify the [MariaDB storage owner](mysql.md#2-verify-the-storage-owner-on-the-primary-pi).**
   Finish any pending recovery first. Run the read-only guard on the primary and
   [simulate upgrades and rollback](../tools/test-mariadb-upgrade.py) offline.
2. **Recheck [placement](#workload-placement).** Use the separate preview and check
   all bound PVs, including the registry. Keep the three unbound static PVs out of
   fresh installations. Use [first-consumer binding](https://kubernetes.io/docs/concepts/storage/storage-classes/#volume-binding-mode)
   with the default `microk8s-hostpath` class. Do not rely on a post-join cordon to
   prevent the first scheduling decision.
3. **Check the network and ingress address.** Use distinct stable node addresses and
   a dedicated MetalLB address outside DHCP. Verify that only the primary can
   [announce the address](https://metallb.io/configuration/_advanced_l2_configuration/).
   [Check DNS and HTTP from the LAN](ingress.md#verify-from-the-lan), especially on
   [Wi-Fi](https://metallb.io/troubleshooting/). Review [NodePort exposure](https://kubernetes.io/docs/concepts/services-networking/service/#type-nodeport)
   on the new host, including database, monitoring and administrative services.
4. **Verify the network path and registry.** Check the active [MicroK8s ports](https://canonical.com/microk8s/docs/ports)
   between trusted peers, including the cluster agent, API, kubelet and Calico overlay.
   Check for overlapping LAN, pod and Service ranges. Select the intended join interface.
   MariaDB, RabbitMQ and Tracker use the same [LAN registry](cluster.md#routing-and-services).
   Verify that `pi_registry` matches the manifests. The MariaDB
   [build](../scripts/build-mariadb.sh), [deploy](../scripts/deploy-mariadb.sh)
   and [upgrade](../scripts/upgrade-mariadb.sh) scripts check the full image reference.

## Joining, testing and removing a worker

Follow the [worker guide](worker.md) for one Pi at a time. Verify membership
and run the isolated [network test](worker-test.md) before extending
[NFS access](nfs.md). Confirm production pod placement, PV bindings, external
ingress and that no extra host maintenance jobs were installed.

Worker removal is manual.

1. Inventory its data and dependent pods, cordon it and
   [drain it safely](https://kubernetes.io/docs/tasks/administer-cluster/safely-drain-node/).
   Stop on unplanned data loss or blocked eviction.
2. For a reachable worker use
   [leave and remove-node](https://canonical.com/microk8s/docs/clustering) in order.
   Handle a failed or unreachable worker separately. Do not force removal as
   a routine retry.
3. Revoke the worker's access to both NFS exports before reusing its address.
   Verify service health and remove the inventory entry last.

## Testing changes

Run `python3 -B tools/test-ansible.py` on the Mac for offline inventory, guard and
syntax checks with SSH disabled. Use [Ansible check mode](https://docs.ansible.com/projects/ansible/latest/playbook_guide/playbooks_checkmode.html)
where supported. Exercise real restarts, interrupted runs and recovery on disposable
hosts. Keep the existing application deployment independent of these tests.
