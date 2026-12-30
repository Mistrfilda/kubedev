# NFS on the primary Pi and verified workers

The [NFS play](../ansible/nfs.yml) prepares a separate NFSv4 export on the primary's
NVMe drive. It never exports the MicroK8s hostpath tree or changes an application claim.
The [smoke test](../storage/nfs-smoke.yaml) uses a new namespace, one `ReadWriteMany`
PVC and two pods on the primary. Use the [worker test](#verify-a-worker)
for cross-node access. Neither test writes to application PVCs.

**Verified on 26 December 2026.** The writer and read-only reader both succeeded
on the primary. After inspection, we removed the two pods, test PVC, namespace,
retained PV and its marker directory. The [status commands](#inspect-the-results)
apply to future runs.

**Verified on 30 December 2026.** The first worker passed the cross-node
read/write test and the read-only OAuth mount check. The test namespace,
claim, retained volume and temporary directory were removed. Enabling
[selected Tracker jobs](worker.md#move-selected-tracker-jobs) is a separate step.

## Preview from the Mac

Use the [private inventory](ansible.md#inventory-and-ownership) with the primary's
stable LAN IPv4 address as `ansible_host`. It must match the Ready node's internal IP.
From the repository root, confirm the checkout, context, namespace and [PV bindings](cluster.md#data-storage).

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/audit.yml --check
ansible-playbook -i "$inventory" ansible/nfs.yml --check
```

The preview inspects the NVMe, export configuration, installed packages, Helm
release and Kubernetes objects. It uses a client-side dry run for the proposed
StorageClass and test manifest. This cannot prove that the server starts, the
driver mounts the volume or a pod can write. No package or chart is installed.

## Prepare the server and storage class

Only run this step when ready to start a network service and install privileged
CSI components. Check the Pi's network exposure and reserve the address first.
Use current APT indexes and a working MicroK8s Helm 3 add-on. Replace `pi_a` with
the primary alias. Append `--ask-become-pass` if sudo requires a password.

```bash
ansible-playbook -i "$inventory" ansible/nfs.yml -e pi_prepare_nfs=pi_a
```

- The [server role](../ansible/roles/nfs_server/tasks/main.yml) installs missing
  NFS packages, configures NFSv4 and exports `/srv/kubedev-nfs` to the primary
  IP. It requires an unused directory or its own matching configuration. Resolve
  conflicts manually. Do not remove an existing export to bypass a failed check.
- The [CSI role](../ansible/roles/nfs_csi/tasks/main.yml) verifies the archive
  against the pinned SHA-256 from the [upstream chart index](https://raw.githubusercontent.com/kubernetes-csi/csi-driver-nfs/master/charts/index.yaml).
  It installs the [NFS driver](https://github.com/kubernetes-csi/csi-driver-nfs/tree/v4.13.6/charts)
  with the [MicroK8s kubelet path](https://canonical.com/microk8s/docs/how-to-nfs)
  and creates `nfs-shared` with NFSv4.1 and `Retain`. Existing classes and the default
  stay in place. A partial failure can leave the host configured. Inspect before retrying.
- The driver creates a subdirectory per volume. The requested size does not
  reserve space on the NVMe. The export uses host-based access and `root_squash`.
  The anonymous identity and the test group share GID 65534. The test PVC holds
  only synthetic data. [Tracker logs and Puppeteer](pvc-migration.md) use three
  separate claims on this export. Keep [OAuth keys](pvc-migration.md#oauth-permissions)
  off this export.

Repeat the preview. Expect zero changes. On the Pi check the existing default with
`/snap/bin/microk8s kubectl get storageclass` and compare the audit with the original.

## Prepare the OAuth export

After the base play succeeds, preview the separate read-only export on the primary.
This check uses sudo to inspect the active export table. The playbook takes the
server address from the private inventory.

```bash
ansible-playbook -i "$inventory" ansible/nfs.yml --check -e pi_prepare_oauth_nfs=pi_a
ansible-playbook -i "$inventory" ansible/nfs.yml -e pi_prepare_oauth_nfs=pi_a
```

The [server tasks](../ansible/roles/nfs_server/tasks/oauth.yml) prepare
`/srv/kubedev-oauth` with owner `33:33`, mode `0700` and `ro,root_squash`
initially for the primary only. The [static PV](../ansible/roles/nfs_csi/tasks/oauth.yml)
uses native NFSv4.1 and reserves `my-pt-oauth-nfs-pv` for
[`default/my-pt-oauth-nfs`](../volumes/my-portfolio-tracker-oauth-nfs-pvc.yaml)
with `ReadOnlyMany`, `Retain` and no StorageClass. The play does not copy keys.
Provision the claim and restore files using the [Tracker guide](my-portfolio-tracker.md#oauth-keys).
Repeat both previews and expect zero changes.

## Verify the test PVC separately

After preparation, run this once. The play refuses to reuse an existing
`kubedev-nfs-test` namespace. It checks the newly bound PV, claim UID, CSI
driver, server, subdirectory and reclaim policy before starting either pod.

```bash
ansible-playbook -i "$inventory" ansible/nfs.yml -e pi_test_nfs=pi_a
```

## Inspect the results

The writer creates a marker. The reader verifies it through a read-only mount.
Both pods should finish in phase `Succeeded` (displayed as `Completed` by kubectl).
On the Pi, check the test claim, both pods and the reader's confirmation.

```bash
/snap/bin/microk8s kubectl -n kubedev-nfs-test get pvc,pods
/snap/bin/microk8s kubectl -n kubedev-nfs-test logs nfs-reader --tail=1
```

The play leaves the test resources available for inspection. After a failure,
check the last completed step before doing anything else. For retirement, verify
the namespace contains only this test and the usual system objects. Record the
claim UID, PV and CSI subdirectory before removing the pods, claim and namespace.
The [Retain policy](https://kubernetes.io/docs/concepts/storage/persistent-volumes/#retain)
leaves the PV and backing files in place. Before removing the released PV, match
its claim UID and subdirectory to the recorded values. Remove only the known
`kubedev-nfs-smoke` marker and its empty directory. Stop if anything else is present.

## Verify a worker

Finish the [worker join and network test](worker.md) first. The worker needs
`nfs-common`, a stable private IPv4 address and the CSI node driver. The primary
must already serve both managed exports and have the expected bound OAuth PV.
Only grant access to trusted machines. NFS trusts numeric user and group IDs,
so a host administrator can impersonate PHP even with `root_squash`.

Run the [worker NFS play](../ansible/worker-nfs.yml) for one worker at a time.
Do not edit exports or run other storage or membership operations in parallel.
Replace `pi_b` with that worker's private inventory alias.

```bash
ansible-playbook -i "$inventory" ansible/worker-nfs.yml --check -e pi_worker=pi_b
ansible-playbook -i "$inventory" ansible/worker-nfs.yml -e pi_worker=pi_b -e pi_prepare_worker_nfs=pi_b
```

The preview validates membership, driver readiness and existing exports.
It cannot exercise the mounts. The apply adds just the selected node IP to
the writable and read-only exports, preserving `root_squash` and previous
clients. It activates missing entries without restarting NFS. Both plays
reject unexpected membership or custom export tables. Keep every joined
worker in the private inventory, including workers without storage access.

The [probe](../ansible/files/worker_nfs_probe.py) creates a uniquely named
`kubedev-nfs-<token>` namespace and an RWX claim named `roundtrip`. It checks
the new PV against the claim UID, CSI server, share, subdirectory and retention
policy before three pods exchange synthetic files.

1. The primary creates test directories and writes a marker as PHP.
2. The worker reads and responds as PHP (`33:33`), writes as Nginx (`101:101`)
   and reads as Morris (`100:100`). PHP separately checks a read-only mount of
   the original OAuth export. It inspects mount flags, file types, ownership,
   modes, size and readability without opening or copying keys.
3. The primary verifies both responses and removes only the synthetic files.
   The probe checks the namespace and released PV identities before deletion.
   The primary removes the empty test directory with `rmdir`.

This tests application identities on scratch storage. It does not validate
the ACLs of production files or perform an OAuth login. Success records the
worker's UID and IP in the `kubedev.io/nfs-verified` node annotation. Reruns
preserve the existing clients and skip the completed test. To allow new
Tracker pods, follow the [separate scheduling opt-in](worker.md#verify-nfs-separately).
It repeats the probe before first granting the label.

If interrupted, inspect the reported namespace, retained PV and directory.
Use the [retirement checks](#inspect-the-results) with the actual test names.
An interrupted apply may leave NFS access active without authorization for
Tracker. After checking the worker identity, repeat the same worker play to
finish the expansion. The primary-only play refuses partial changes. A
changed UID, address or missing client needs manual review. Retire access to
both exports before reassigning an IP. No play removes existing clients.
NFS on the primary drive still provides no second copy.
