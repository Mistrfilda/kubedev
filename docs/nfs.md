# Test NFS on the primary Pi

The [NFS play](../ansible/nfs.yml) prepares a separate NFSv4 export on the primary's
NVMe drive. It never exports the MicroK8s hostpath tree or changes an application claim.
The [smoke test](../storage/nfs-smoke.yaml) uses a new namespace, one `ReadWriteMany`
PVC and two pods. This stage targets the current **single-node** cluster.

**Verified on 26 December 2026.** The writer and read-only reader both succeeded
on the primary. After inspection, we removed the two pods, test PVC, namespace,
retained PV and its marker directory. The [status commands](#inspect-the-results)
apply to future runs. Testing across nodes still requires a worker.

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
for the primary only. The [static PV](../ansible/roles/nfs_csi/tasks/oauth.yml)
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

Before adding another node, extend the export allowlist and install the worker client.
After the join, test a writer and reader on separate nodes before scheduling any
NFS-backed workloads on the worker. NFS on the same drive does not provide a second copy.
