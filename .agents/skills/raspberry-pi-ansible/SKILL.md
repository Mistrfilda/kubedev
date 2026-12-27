---
name: raspberry-pi-ansible
description: Prepare, inspect or update Raspberry Pi hosts using this repository's Ansible playbooks. Use for inventory, first boot, primary provisioning, worker joins and verification, APT upgrades and host cron jobs, or when changing and testing these playbooks.
---

# Raspberry Pi host automation

Use the [quick start](../../../ansible/README.md) from the repository root on the Mac.
Follow [AGENTS.md](../../../AGENTS.md#local-settings) for private files. Keep the real
inventory outside the checkout. The Tracker version updater can rewrite ignored files.

## Choose the operation

- **New machine.** Start with [first boot and SSH](../../../docs/ansible.md#first-boot-and-ssh-access).
  Confirm the host key independently. Use the private inventory with `validate.yml`
  for a local check. The example inventory is for offline tests.
- **Existing installation.** Use `audit.yml --check` to inspect the checkout and cluster.
  It requires both to be present. Keep the output private.
- **Provisioning.** Preview [site.yml](../../../ansible/site.yml) with `--check`.
  It targets only the primary. A clean host may stop at missing prerequisites.
  For an authorized apply use `pi_prepare_primary` with the exact primary alias.
  After a requested manual reboot repeat the same command, then preview again.
  Look for the final audit as well as `changed=0`.
- **Worker.** Follow the [worker guide](../../../docs/worker.md) for one Pi at a
  time. Preview `worker-preflight.yml` on the primary first. Never print or save
  invitations. Inspect partial joins before retrying. Run the isolated network
  test before extending NFS. Only enable Tracker scheduling with explicit approval.
- **OS packages.** Use [apt.yml](../../../docs/ansible.md#update-debian-packages)
  separately. A preview uses existing indexes. A refresh writes indexes, and an
  upgrade may restart services. Keep Snap refreshes and MicroK8s upgrades separate.
- **Placement.** After registry setup, preview [placement.yml](../../../ansible/placement.yml)
  separately. Use `pi_prepare_placement` with the primary alias to apply. The
  [first registry patch](../../../docs/ansible.md#workload-placement) restarts the registry.
- **Storage.** The [NFS play](../../../docs/nfs.md) has separate opt-ins for
  setup, a one-off test and the read-only OAuth export. Preview the selected
  operation first. Preserve the active Tracker volumes and the
  [released OAuth PV](../../../docs/pvc-migration.md#retirement). Do not recreate
  the old hostpath claims or use real files in a test.
- **Host jobs.** [Maintenance](../../../docs/ansible.md#prepare-host-maintenance)
  prepares files without enabling schedules. Existing jobs keep running. Check
  for a private downloader before assuming a fresh restore is complete. Activate
  jobs and retention separately only within the requested scope.

## Run and verify

- Keep the localhost validation play in the run. Omitting it with `--limit` breaks
  the identity checks. Select a worker with `pi_worker` and the exact inventory alias.
- Preview the narrowest applicable play before an authorized change. If a run fails,
  inspect the completed stages before retrying. Verify the node and affected services
  afterwards. Report predicted changes separately from applied ones.
- Test changes offline with `python3 -B tools/test-ansible.py`. Use simulated commands
  for writes, reboot boundaries and partial runs. Keep the standalone plays and
  [combined setup](../../../docs/ansible.md#prepare-the-primary) consistent. For
  worker changes run the [additional offline tests](../../../AGENTS.md#local-checks).
