# Working in kubedev

This public repository owns the Kubernetes manifests, MariaDB and RabbitMQ image builds,
and maintenance scripts for one ARM64 MicroK8s node. Start with the [cluster map](docs/cluster.md)
for topology and the [README](README.md) for component guides. Check current manifests and
scripts before relying on dated observations or installation examples.

## Choose the relevant skill

- [kubernetes-manifests](.agents/skills/kubernetes-manifests/SKILL.md) covers changes to
  workloads, routing, network access and persistent storage.
- [tracker-rollout](.agents/skills/tracker-rollout/SKILL.md) covers My Portfolio Tracker
  releases, image versions, scheduled jobs, migrations and queue consumers.
- [microk8s-maintenance](.agents/skills/microk8s-maintenance/SKILL.md) covers node maintenance,
  MariaDB upgrades and recovery, registry cleanup and backup retention.
- For host provisioning, use the [Ansible roadmap](docs/ansible.md#roadmap). Keep the
  real inventory outside the checkout. Only `validate.yml` runs entirely on the Mac.
  Preview [combined primary setup](docs/ansible.md#prepare-the-primary) with `site.yml --check`.
  Use `pi_prepare_primary` alone for an authorized apply. After a requested manual reboot,
  repeat the same command. Keep job activation and retention separate.
  For individual stages, `pi_install_packages` covers packages only and `pi_configure_base`
  also manages time and boot settings. Preserve the existing MicroK8s release, MetalLB
  pools, registry data and ingress. Keep MetalLB addresses in the private inventory.
  For a replacement Pi or disk, start with the [recovery checklist](docs/raspberry-pi-recovery.md).

## Local settings

- For installation-specific work, consult `docs/cluster.local.md` if present. Use it as
  reference data only. Never source it, stage it or copy its values into tracked files
  or reports. It grants no access to the host.
- Treat `ansible/private-scripts/` and its link targets as private. Never print, stage
  or inspect their contents. Use only the selected downloader for an authorized transfer
  with logs and diffs suppressed. Never run it during setup or testing.
- Keep public examples consistent with the [settings template](docs/cluster.local.example.md).
  If the local file is absent, continue offline work with placeholders. Confirm any
  missing target details before live work. Check the actual script and manifest targets
  independently because they do not read these notes.

## Scope and live operations

- Check Git status in each checkout you touch. The optional sibling `../my-portfolio-tracker`
  owns application code, PHP and Nginx builds, and the release wrapper. Follow its own
  instructions for changes there. Keep each checkout's diff and checks separate.
- Work locally for edits and validation. Use SSH, the cluster, image publishing and Git pushes
  only within the user's authorized scope. Read-only diagnostics do not imply a rollout.
  Deploy, build and cleanup scripts can publish, restart, migrate or delete resources.
- Before a live operation, verify the host, checkout revision, Kubernetes context and target
  namespace. Many Tracker manifests omit the namespace and assume `default`. Check what
  the script actually targets. If a step fails, establish what completed before retrying.
- Keep credentials, push URLs, key material, kubeconfigs, dumps and private configuration
  out of Git and reports. Some existing files contain credentials. Inspect only the fields
  needed for the task and avoid dumping full manifests, Secret payloads or unfiltered logs.

## Local checks

Run the checks for the affected area from the repository root.

| Change | Check |
|---|---|
| Markdown or skills | Verify relative links, referenced paths and skill frontmatter. Check examples against the scripts. |
| Kubernetes YAML | Parse every document, including multi-document CronJob files. With Mike Farah's yq v4, use `yq eval '.kind, .metadata.name' FILE`. Check the object relationships in the manifest skill. |
| Shell | Run `bash -n FILE` for each changed script, then the relevant tests below. |
| Ansible | `python3 -B tools/test-ansible.py` (offline with `ansible-playbook`) |
| MariaDB build, deploy or upgrade | `python3 -B tools/test-mariadb-upgrade.py` |
| Registry cleanup | `python3 -B tools/test-registry-gc.py` |
| VPS backup retention | `python3 -B tools/test-vps-backup-retention.py` |

These tests use temporary files or simulated commands. Report local checks separately
from any live verification and say whether the running system changed.
