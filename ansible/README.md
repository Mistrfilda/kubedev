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

## Check one stage

```bash
# Validate the inventory locally without SSH
ansible-playbook -i "$inventory" ansible/validate.yml

# Inspect the running primary, MicroK8s and persistent volumes over SSH
ansible-playbook -i "$inventory" ansible/audit.yml --check

# Preview host packages, time zone, NTP and memory cgroups over SSH
ansible-playbook -i "$inventory" ansible/bootstrap.yml --check

# After base setup, preview MicroK8s, user access and registry settings
ansible-playbook -i "$inventory" ansible/microk8s.yml --check

# On a Ready primary, list missing add-ons and verify the active ones
ansible-playbook -i "$inventory" ansible/primary.yml --check

# After registry setup, preview primary labels, hostpath checks and registry placement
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
The [NFS play](../docs/nfs.md) targets the single-node cluster. Base installation,
the one-off read/write test and the [read-only OAuth export](../docs/nfs.md#prepare-the-oauth-export)
have separate opt-ins. The play never copies OAuth keys.

Use the [parallel Traefik test](../docs/ingress.md) to check a second LAN address
without changing DNS. Keep a successful trial running for the
[Service migration](../docs/ingress.md#migrate-the-existing-service). Pause
`site.yml` and `primary.yml` until one pool matches the private inventory again.
If the MetalLB address becomes unreachable over Wi-Fi, see the
[optional Wi-Fi workaround](../docs/ingress.md#optional-wi-fi-workaround)
and its rollback instructions.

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
