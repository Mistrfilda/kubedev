# Add a MicroK8s worker

The primary keeps the control plane, local disks, registry and NFS server.
Join one Pi at a time. The first worker passed the membership, registry,
Gotenberg and NFS checks on 30 December 2026. See the [roadmap](ansible.md#roadmap)
for the remaining Tracker checks.

## Before the worker arrives

Run these commands from the repository root on the Mac with `ansible-core`
2.19+ and the [private inventory](ansible.md#inventory-and-ownership). Leave
`workers.hosts` empty until the new Pi has a stable address. Omit `--limit`
throughout this guide so the local and primary checks can run.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/worker-preflight.yml --check
```

This [read-only preflight](../ansible/worker-preflight.yml) checks the
primary, MicroK8s channel, running kube-proxy mode, [placement](ansible.md#workload-placement), registry
volume, Traefik, MetalLB, Calico, cluster networks and workload selectors.
Resolve any pending placement changes on the primary first. Also review
[network access](ansible.md#before-admitting-the-first-worker), including
NodePorts that may become reachable through the new Pi.

## Prepare the OS and inventory

1. Follow [first boot and SSH](ansible.md#first-boot-and-ssh-access) on a clean
   64-bit Debian or Raspberry Pi OS installation. Set a unique short hostname,
   verify the SSH host key and confirm key-based login. Use Python 3.11+ with
   `python3-apt`, cgroup v2, a time service and the Pi firmware partition at
   `/boot/firmware`. Check `sudo -n true` and refresh the worker's package
   indexes with `sudo apt-get update`. Ansible uses sudo even for some checks.
2. Reserve a stable private IPv4 address on the same LAN as the primary. Use
   numeric addresses for both SSH targets and set the shared `pi_registry` to
   the primary IPv4 address followed by `:32000`. Keep `pi_metallb_ip` separate.
   The worker must reach the primary directly on TCP 25000, 16443 and 32000.
   Allow the primary to reach the worker kubelet on TCP 10250. Check the
   [MicroK8s network requirements](https://canonical.com/microk8s/docs/ports)
   and NFS access between trusted nodes.
3. In the private copy of [inventory.example.yml](../ansible/inventory.example.yml),
   add the worker under `all.children.pi_cluster.children.workers.hosts`.
   Replace the placeholders below. Keep the primary checkout, context,
   downloader and Wi-Fi settings on the primary only.

```yaml
workers:
  hosts:
    pi_b:
      ansible_host: "<worker-private-ipv4>"
      ansible_user: "<worker-ssh-user>"
      k8s_node_name: "<worker-short-hostname>"
```

## Preview and join

On a clean worker the [MicroK8s role](ansible.md#prepare-microk8s) sets
[nftables](cluster.md#routing-and-services) before the first start. This lets
MicroK8s run on the Pi's 6.18.65 kernel without legacy `ip_tables`.
Verify the primary is on the [target channel](k8s-update.md) `1.37/stable`
before adding a worker.
The play checks the running proxy on the primary and on the new worker before
requesting an invitation. A failed check stops enrollment. Inspect any partial
installation on the worker before retrying.

Set `worker` to the inventory alias. The commands below reuse these shell
variables. Review each preview before running the corresponding apply.

```bash
worker=pi_b
ansible-playbook -i "$inventory" ansible/worker.yml -e "pi_worker=$worker" --check
```

[worker.yml](../ansible/worker.yml) runs the primary preflight again and
checks the selected Pi's identity, route, subnet, registry and local snap
state. A clean-host preview can stop at missing prerequisites. It never
requests an invitation.

```bash
ansible-playbook -i "$inventory" ansible/worker.yml -e "pi_worker=$worker" -e "pi_join_worker=$worker"
```

The apply installs base packages and the NFS client, checks the clock, sets
[console boot and headless services](../ansible/README.md#run-the-pis-as-headless-servers)
and configures memory cgroups. **If it stops for boot changes**, reboot only the
worker manually. Wait for SSH and repeat the same preview and apply. The
play installs MicroK8s on the primary's release channel and configures the
registry client. It leaves cluster administration, add-ons, the deployment
checkout, cron jobs and backups on the primary. It does not add the worker
SSH user to the `microk8s` group.

On workers running NetworkManager, the [base role](../ansible/roles/pi_base/tasks/worker_network.yml)
adds `cali*` to the unmanaged interfaces in
`/etc/NetworkManager/conf.d/90-kubedev-calico.conf`. It reloads the configuration
without restarting network connections. A generic Ethernet profile can otherwise
claim a pod interface and remove its route during DHCP. See
[Calico's NetworkManager guidance](https://docs.tigera.io/calico/latest/operations/troubleshoot/troubleshooting#configure-networkmanager).

Only a snap installed in this run can receive a new invitation. The play
requests a [single-use token](https://canonical.com/microk8s/docs/command-reference)
on the primary, selects its LAN endpoint with the certificate fingerprint,
and joins with [`--worker`](https://canonical.com/microk8s/docs/clustering).
Invitation tasks suppress output. An unused token has no time expiry. Never
paste the join command or token into inventory, logs or support requests.

## Verify membership and network access

```bash
ansible-playbook -i "$inventory" ansible/worker-verify.yml -e "pi_worker=$worker" --check
ansible-playbook -i "$inventory" ansible/worker.yml -e "pi_worker=$worker" --check
```

The [verification play](../ansible/worker-verify.yml) matches the primary's
Ready worker record with the host's address, boot ID and local worker state.
Both the post-join check and later previews require the worker's local
`http://127.0.0.1:10249/proxyMode` endpoint to report `nftables`.
A healthy repeat of `worker.yml` skips the invitation and join. Expect
`changed=0` once the host configuration has converged.

Next, run the [isolated registry and Gotenberg test](worker-test.md) while
Tracker is stable. A fresh test namespace is created and removed on each
authorized run.

```bash
ansible-playbook -i "$inventory" ansible/worker-test.yml -e "pi_worker=$worker" --check
ansible-playbook -i "$inventory" ansible/worker-test.yml -e "pi_worker=$worker" -e "pi_test_worker=$worker"
```

A joined worker can receive unconstrained pods immediately. The test does
not move existing workloads. Tracker still requires its own placement label.

If short checks pass but longer jobs lose DNS, check `nmcli device status`
on the worker while a pod is running. Its `cali*` interface should stay
`unmanaged`, and `ip route get <pod-ip>` should use that interface. Repeat
DNS queries from the pod and check the reverse path from the primary for
several minutes. Host DNS can work while the pod route is missing.

## Verify NFS separately

Review the [NFS procedure](nfs.md#verify-a-worker) first. Only grant access to
a trusted Pi. The next apply extends both managed exports to this worker.
It checks cross-node access with disposable storage and verifies the read-only
OAuth mount without reading keys. It records `kubedev.io/nfs-verified` on
the node, tied to its UID and IP. A replacement node needs a new check.

```bash
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" --check
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" -e "pi_prepare_worker_nfs=$worker"
```

**Stop here to keep Tracker on the primary.** Before allowing Tracker on
the worker, update the primary's checkout to match the reviewed revision on
the Mac. Both the label preview and apply compare the [placement guard](../scripts/check-placement.py)
before changing exports. Both scopes repeat the isolated NFS probe before the
first grant. Choose one scope per worker. The play refuses to change an
existing scope automatically.

## Move selected Tracker jobs

Use the limited scope for the first stage. It grants `kubedev.io/tracker-nfs=jobs`.
Only `php-monitoring-push-monitors`, `php-harvest-download`,
`php-download-all-data` and `php-download-dividends` in the
[scheduled jobs](../cronjobs/my-portfolio-tracker-cronjobs.yaml) accept this
value. They prefer it, with `true` on the primary as a fallback for new pods.
The other 13 templates, including both consumers, and the web pods require
`true`. A scheduling preference does not restart an interrupted task.

```bash
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" \
  -e "pi_prepare_worker_nfs=$worker" -e "pi_enable_tracker_jobs=$worker" --check
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" \
  -e "pi_prepare_worker_nfs=$worker" -e "pi_enable_tracker_jobs=$worker"
```

For a staged rollout from the old selectors, keep full releases paused.
Change only the pod template placement of the monitoring CronJob in
`default`. Preview the patch with `--dry-run=server`, then replace its
original node selector with the manifest's node affinity in a single patch.
Wait for the next scheduled Job, check its owner, node, exit status and
application result, then repeat for Harvest. Preserve schedules, suspension,
commands, images and mounts. Verify both jobs on the worker before changing
the data and dividend imports. A full Tracker release applies all four templates.
Granting the label enables all matching templates already in the cluster.

To roll back all four, verify the worker identity and remove only the
`kubedev.io/tracker-nfs=jobs` label from that worker. Existing pods continue.
Check the next scheduled pods on the primary. To revert only one job,
restore its original `kubedev.io/tracker-nfs: "true"` node selector and
remove its node affinity together. Keep the manifest in sync before the
next release. Leave the NFS verification and exports in place.

### Verify the full data import

Before changing `php-download-all-data`, confirm that Harvest finished both
the income download and the goal update on the worker. Check for active
imports. Use the same placement-only patch as above. Observe the next
scheduled run instead of starting another import. The three starts at
minutes 25, 35 and 45 share Puppeteer request and result files. Harvest
also updates goals at minute 30. Check for overlapping runs before retrying.

Verify the Job owner, node, exit status, restarts and duration. Check the
currency, browser price, Twelve Data and PSE steps, followed by portfolio
statistics and goals. Compare requested, downloaded and imported counts
within that run before the next batch replaces the files. A later batch
can legitimately have no outstanding prices. Check for item errors even
when the Job succeeded. Keep financial data and unfiltered logs private.

### Verify the dividend import

`php-download-dividends` runs at 06:00 on Monday, Wednesday and Friday
in the controller's time zone. Keep its schedule and use the next regular
run. The import can send notifications and queue recalculations. Both this
job and the full data import generate the Puppeteer request files.

Check the Job owner, node, restarts and exit status. Before the next full
data import overwrites the requests, compare the requested and archived
asset IDs for that run without printing them. Check for missing results
and scraper errors. A successful check can return zero dividend rows.
Confirm that the JSON import and subsequent dividend record processing
both finished, even if Kubernetes reports a successful Job.

## Allow all Tracker pods

Only with separate approval, use the broader option on an unlabeled worker to grant
`kubedev.io/tracker-nfs=true`. That label makes the worker eligible for
**all** pods matching it, including new Tracker jobs and replacement web pods.
It does not start a scraping job or force a rollout.

```bash
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" \
  -e "pi_prepare_worker_nfs=$worker" -e "pi_enable_tracker_nfs=$worker" --check
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e "pi_worker=$worker" \
  -e "pi_prepare_worker_nfs=$worker" -e "pi_enable_tracker_nfs=$worker"
```

## Interrupted joins and removal

On a mismatch or interrupted join, stop and inspect membership on the primary
and the snap state on the selected worker. A standalone installation, stale
node or partial join needs manual review. Check for an unused invitation on
the primary before requesting another. Use the read-only verification play
when the worker appears Ready. The playbooks never reset a node automatically.

To retire a worker, follow the [manual removal steps](ansible.md#joining-testing-and-removing-a-worker).
Removing a host from inventory alone neither evicts pods nor revokes NFS access.
