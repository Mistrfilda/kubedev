# Ansible quick start

After [first boot and SSH setup](../docs/ansible.md#first-boot-and-ssh-access),
run the combined preview from the repository root on the Mac with `ansible-core` 2.19+
and a [private inventory](../docs/ansible.md#inventory-and-ownership).

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/site.yml --check
```

The preview targets the primary only and stops at missing prerequisites on a fresh Pi.
Review the [setup steps and effects](../docs/ansible.md#prepare-the-primary) before applying.
Replace `pi_a` with the primary alias and add `--ask-become-pass` if sudo requires a password.

```bash
ansible-playbook -i "$inventory" ansible/site.yml -e pi_prepare_primary=pi_a
```

If prompted, reboot manually and rerun the same command. Repeat the preview
after setup. Existing cron jobs stay active. New schedules require separate opt-ins.

Both Pis use the [shared MicroK8s channel](group_vars/pi_cluster.yml) `1.37/stable`.
Ansible installs the snap only on a clean host. If the installed version or channel
does not match, it stops for a [manual upgrade](../docs/k8s-update.md). Check
the running kube-proxy mode (`nftables`) on both nodes and verify cluster DNS
after upgrading. The [Dashboard removal play](disable-dashboard.yml) is only for
legacy installations that still list the Dashboard add-on in the core catalog.

After the primary has Helm 3 and MetalLB, [install or verify Traefik](../helm/traefik/README.md)
manually on the primary. Confirm its dedicated address before running `placement.yml`.
Ansible leaves Traefik installation and upgrades to the operator.

## Check one stage

```bash
# Validate the inventory locally without SSH
ansible-playbook -i "$inventory" ansible/validate.yml

# Inspect the running primary, MicroK8s and persistent volumes over SSH
ansible-playbook -i "$inventory" ansible/audit.yml --check

# Preview host packages, console boot, optional services, time zone, NTP and memory cgroups
ansible-playbook -i "$inventory" ansible/bootstrap.yml --check

# After base setup, preview MicroK8s, user access and registry settings
ansible-playbook -i "$inventory" ansible/microk8s.yml --check

# On a Ready primary, list missing add-ons and verify the active ones
ansible-playbook -i "$inventory" ansible/primary.yml --check

# Once the registry and the manual Traefik release are ready, preview placement
ansible-playbook -i "$inventory" ansible/placement.yml --check

# Preview the checkout and private downloader and check the three host cron jobs
ansible-playbook -i "$inventory" ansible/maintenance.yml --check

# Preview isolated NFS storage and validate the test PVC without creating it
ansible-playbook -i "$inventory" ansible/nfs.yml --check
```

Run the standalone audit once the checkout and MicroK8s are in place. Apply
[workload placement](../docs/ansible.md#workload-placement) separately before the
first application deployment. The first registry selector change restarts it. Keep the
[private downloader](../docs/ansible.md#prepare-host-maintenance) outside Git and link
it into `ansible/private-scripts/`. A missing local copy leaves the remote file alone.
The [NFS play](../docs/nfs.md) manages storage on the primary. Base installation,
the one-off read/write test and the [read-only OAuth export](../docs/nfs.md#prepare-the-oauth-export)
have separate opt-ins. The play never copies OAuth keys.

Reserve a dedicated `pi_metallb_ip` outside DHCP and all node addresses.
`placement.yml` restricts the default MetalLB announcement to the labeled
primary. Repeat its preview and expect `changed=0`. See the [ingress guide](../docs/ingress.md)
for LAN checks and the optional Wi-Fi workaround.

## Run the Pis as headless servers

The [base role](roles/pi_base/tasks/headless.yml) sets the next boot to
`multi-user.target` without restarting the Pi or switching the running target.
It stops and masks installed WayVNC, CUPS, ModemManager, Bluetooth, colord and
triggerhappy units, including their listed sockets and paths. Masking prevents
automatic reactivation, including via D-Bus. Missing units are skipped. The role
leaves the packages installed and stops for review on custom systemd overrides.
Use SSH because an active WayVNC session will disconnect.

These settings run during primary and worker provisioning and full base setup.
The packages-only mode skips them. To use [just this stage](headless.yml) on
existing Pis, preview all hosts, then select one inventory alias at a time.
Keep the localhost inventory validation in the run.

```bash
ansible-playbook -i "$inventory" ansible/headless.yml --check
ansible-playbook -i "$inventory" ansible/headless.yml -e pi_headless=pi_a
ansible-playbook -i "$inventory" ansible/headless.yml -e pi_headless=pi_b
ansible-playbook -i "$inventory" ansible/headless.yml --check
```

Expect `changed=0` on the repeat preview. To restore a service, remove the
relevant units from the role first, then use `systemctl unmask` and start the
previously active units on the Pi. To restore desktop boot, first verify the
display manager and desktop session, then use `systemctl set-default graphical.target`
and adjust the role before running it again.

## Manage Uptime Kuma

Follow the [one-time export and restore guide](../docs/uptime-kuma.md#manage-the-monitoring-configuration)
after deploying Kuma and creating the dashboard account. The separate
[Kuma play](uptime-kuma.yml) uses `~/.config/kubedev/uptime-kuma.yml` on the Mac.
Once the private file exists, preview differences without logging into the dashboard.
For unattended applies without two-factor authentication, optionally
[save the dashboard login on the Mac](../docs/uptime-kuma.md#save-the-dashboard-login-on-the-mac).

```bash
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml --check
```

## Add a worker

Check the primary now, even with no worker in inventory.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/worker-preflight.yml --check
```

Once the new Pi has SSH access and a stable address, follow the
[worker guide](../docs/worker.md) for inventory, worker-only enrollment,
the registry and Gotenberg test, and NFS verification. Each change targets
one worker alias. Enabling Tracker scheduling takes a separate opt-in.

## Debian package updates

Run [APT maintenance](../docs/ansible.md#update-debian-packages) separately from `site.yml`.
Preview using cached indexes, or refresh them and preview without installing packages.

```bash
ansible-playbook -i "$inventory" ansible/apt.yml --check
ansible-playbook -i "$inventory" ansible/apt.yml -e pi_update_cache=pi_a
```

To refresh and upgrade installed packages in a maintenance window, run the following
command. Services may restart. The playbook leaves reboots to the operator.

```bash
ansible-playbook -i "$inventory" ansible/apt.yml -e pi_upgrade_packages=pi_a
```

## Reading the play recap

```text
pi_a : ok=15  changed=0  unreachable=0  failed=0  skipped=4
```

- `ok=15` means 15 tasks succeeded. Skipped tasks include changes excluded from the preview.
- `changed=0` means Ansible predicts no configuration changes.
- `unreachable=0` and `failed=0` mean Ansible reached the host and no tasks failed.

Also check for `NTPSynchronized=yes` and `memory_active: true` in the output.
See [base setup](../docs/ansible.md#apply-base-settings) for changes and reboot checks.
