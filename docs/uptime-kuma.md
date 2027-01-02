# Uptime Kuma

After [primary placement](ansible.md#workload-placement), deploy
[Uptime Kuma](https://github.com/louislam/uptime-kuma) from the primary with
[`bash scripts/deploy-uptime-kuma.sh`](../scripts/deploy-uptime-kuma.sh).
It checks the current binding and creates a missing claim on first installation.
The steps below describe how to apply the manifests manually.

## Create the namespace

Run this command from the repository root.

```shell
python3 -B scripts/check-placement.py uptime-kuma
microk8s kubectl apply -f namespace/uptime-kuma-namespace.yaml
```

## Create the claim on a fresh install

Skip this step if the claim already exists. The default `microk8s-hostpath`
class provisions the disk when the first pod is scheduled on the primary.
Leave the unrelated static `uptime-kuma-pv` unused.

```shell
microk8s kubectl create -f volumes/uptime-kuma-pvc.yaml
```

## Deploy the StatefulSet and Service

```shell
microk8s kubectl apply -f deployment/uptime-kuma-deployment.yaml
microk8s kubectl apply -f services/uptime-kuma-service.yaml
```

## Manage the monitoring configuration

Run the [standalone play](../ansible/uptime-kuma.yml) on the Mac with the
[private inventory](ansible.md#inventory-and-ownership). Substitute the primary
alias for `pi_a`. The play checks the host, context, running pod and data mount.
It targets the single-user SQLite installation in `louislam/uptime-kuma:2.5.9`
and uses its bundled SQLite CLI and Socket.IO client. Check the schema and API in
an isolated instance before changing the version guard. No Galaxy collection is required.

### Adopt an existing instance once

Start with the configured, running instance. Preview the export, then save it.
Skip this step if you already have the private YAML.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml --check -e pi_export_kuma=pi_a
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml -e pi_export_kuma=pi_a
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml --check
```

Export creates `~/.config/kubedev/uptime-kuma.yml` once with mode `0600` in a
private directory (`0700`). It refuses replacement and symlinks. The document
contains plaintext push tokens, connection strings, HTTP credentials and the
Discord webhook. Keep it outside Git and back it up securely off both machines.
Keep Ansible debug logging off. The play reads SQLite in read-only mode over SSH.
Only counts and the positions and field names of proposed changes appear in the recap.

### Save the dashboard login on the Mac

This step is optional. From the repository root, run the
[local setup play](../ansible/save-kuma-login.yml) once in a terminal.
Use your Uptime Kuma dashboard account at the two hidden prompts.

```bash
ansible-playbook -i localhost, ansible/save-kuma-login.yml
```

The play runs on the Mac without contacting the Pi or testing the login. It
creates `~/.config/kubedev/uptime-kuma-login.yml` with mode `0600` in the
private directory (`0700`). The file contains **plaintext** `username` and
`password` strings. Keep it out of Git, shared folders and logs. Anyone who
can read it can use the password. Keep [Ansible debug logging](https://docs.ansible.com/projects/ansible/latest/reference_appendices/logging.html)
off. Setup refuses to overwrite an existing file.

The normal apply command below reads the login only when a reviewed change
is pending. Check mode, export and unchanged runs skip it. The controller
rejects unsafe permissions, links, duplicate keys and unexpected fields.
Move the login file out of the way to return to interactive prompts or rerun
setup after a password change. Remove any obsolete copy securely.

If the Kuma account has two-factor authentication enabled, each apply with
changes still prompts for a fresh code. The play never saves that code or
the second-factor secret.

### Edit and apply

Edit the private YAML directly. Its three lists hold Discord notifications,
monitors (including groups) and status pages. Use unique names for monitors and
notifications, and slugs for pages. References use names so a fresh database
can assign new IDs. Treat a rename as a separate migration. A push monitor
requires a unique token which stays fixed after creation. For example, an entry
in the `monitors` list could look like this after substituting private values.

```yaml
- name: Example scheduled job
  type: push
  parent: Example group
  active: true
  interval: 1200
  retryInterval: 1200
  maxretries: 0
  resendInterval: 0
  notifications: [Example channel]
  pushToken: "<unique private token shared with the sender>"
```

Set `parent: null` for top-level items. Intervals are in seconds. Use
`notifications: []` for no alerts. Run a preview and check the one-based list
positions against the private document. Apply only after reviewing the changes.

```bash
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml --check
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml -e pi_apply_kuma=pi_a
ansible-playbook -i "$inventory" ansible/uptime-kuma.yml --check
```

Without a [saved login](#save-the-dashboard-login-on-the-mac), enter the
dashboard username and password at the hidden prompts when changes are pending.
Keep credentials for the dashboard out of the monitor definitions.
The [controller plugin](../ansible/roles/uptime_kuma/action_plugins/kuma_sync.py)
sends changes through SSH to the [Kuma client](../ansible/roles/uptime_kuma/files/apply.js)
inside the pod. Only the authenticated application API performs writes.
Creating or editing active monitors can start checks and send alerts. There is
no automatic deletion of omitted objects. The play refuses to remove existing
public groups or monitor links. It verifies the result with a fresh
[read-only query](../ansible/roles/uptime_kuma/files/snapshot.sql).
If a run stops partway through, preview the remaining changes before retrying.
Expect `changed=0` after convergence.

### Restore after a disk failure

1. Prefer a consistent backup of the bound `/app/data` volume for history,
   user accounts, uploads and instance settings. If it is unavailable, deploy
   an empty Kuma of the tested version, choose SQLite and create the dashboard
   account. Do not export the empty instance.
2. Restore the private YAML to the Mac. Verify the [assigned NodePort](traefik.md#nodeport-clients)
   and node address against the push senders. A new Service can receive a different
   port. Reconcile endpoints before activating the jobs.
3. Use the preview and apply commands above. The play supports groups, push,
   HTTP with no authentication or Basic Auth, TCP port and MySQL checks,
   Discord and the standard status page with its public group links. Proxies,
   tags, uploaded logos and other providers or monitor types need a separate
   migration. Configure custom status page domains separately.
4. Verify the page and notification bindings and wait for normal heartbeats
   from the scheduled senders. A clean preview verifies configuration only.
   Use isolated targets and synthetic credentials for rehearsals.
