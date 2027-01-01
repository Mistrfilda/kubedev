# Update MicroK8s on both Pis

Both Pis moved from 1.36.2 (`1.36/stable`) to 1.37.4
(`1.37/stable`) on 1 January 2027. The [Ansible channel](../ansible/group_vars/pi_cluster.yml)
controls fresh installs and validation. Refresh existing nodes manually.
Keep [Debian package updates](ansible.md#update-debian-packages) separate.

## Before the maintenance window

- Check the [release notes](https://canonical.com/microk8s/docs/release-notes).
  The 1.37 refresh removes the obsolete kubelet `--containerd` flag. Keep it
  out of custom launch files. The cluster DNS defaults stay the same.
- Verify each SSH target and the [primary checkout, context and namespace](cluster.md#node-and-access).
  Compare `snap list --all microk8s` and `snap info microk8s` on both Pis.
  The channel can offer a newer patch. Check the target version before each refresh.
- Verify a private [dqlite backup](https://canonical.com/microk8s/docs/command-reference#microk8s-dbctl)
  and the [off-host recovery copies](raspberry-pi-recovery.md#what-to-store-off-the-pi).
  Verify that the MariaDB backup can be restored and check the registry images,
  RabbitMQ data, Kuma and NFS files including OAuth. A dqlite backup excludes volume contents.
- Record node readiness, scheduling state, labels, [volume bindings](cluster.md#data-storage),
  network settings and active jobs privately. Avoid deployments and wait for
  long-running imports to finish. Allow for an API and application interruption.

## Refresh the control plane first, then the worker

The primary is the only control plane and owns the local volumes, registry
and NFS exports. The second Pi is a worker only. Canonical's [multi-node
procedure](https://canonical.com/microk8s/docs/upgrading) normally drains each
node. Here, use a temporary cordon to block new scheduling while keeping
existing pods in place. Evicting primary-only workloads would leave them
without an eligible node. A cordon cannot guarantee uninterrupted service.

Repeat these steps for **one Pi at a time**. Run all Kubernetes commands
on the primary. Set `NODE` to the verified Kubernetes name of the current Pi.

1. Confirm both nodes are Ready and schedulable. Investigate an existing
   cordon before continuing. On the primary, run
   `/snap/bin/microk8s kubectl cordon "${NODE:?}"`.
2. In the SSH session on the **selected Pi**, refresh only MicroK8s.

   ```bash
   sudo snap refresh microk8s --channel=1.37/stable
   snap list microk8s
   # Once kubelite is running, verify the active proxy mode.
   curl -q --noproxy '*' -fsS --max-time 5 http://127.0.0.1:10249/proxyMode
   ```

3. Expect `nftables`. From the primary, check the API and wait for the node
   to register with the target version. Confirm its role and labels are intact.

   ```bash
   /snap/bin/microk8s kubectl get --raw=/readyz
   /snap/bin/microk8s kubectl get nodes -L kubedev.io/primary,kubedev.io/tracker-nfs
   ```

4. Once the upgraded node is Ready, remove only the cordon created in step 1
   with `/snap/bin/microk8s kubectl uncordon "${NODE:?}"`. Verify scheduling,
   Calico, DNS, registry access via the primary LAN address and application
   readiness before touching the next Pi.

If a step fails, stop and inspect `snap changes`, the installed revisions and
node state before retrying. Keep the other Pi untouched. Review the
[recovery checklist](raspberry-pi-recovery.md) before reverting a snap or
restoring data. A Kubernetes minor-version downgrade is unsupported.

## Verify the cluster and review add-ons separately

After both nodes match, repeat the [primary and placement previews](ingress.md#restore-and-verify-the-address)
and [worker verification](worker.md#verify-membership-and-network-access).
Check cross-node DNS and Gotenberg, the worker's unmanaged Calico interfaces,
the dedicated MetalLB address, [LAN routing](ingress.md#verify-from-the-lan),
queue consumers, scheduled jobs and monitoring. Match all eight bound claims
to their original volumes. Preserve the NFS exports, read-only OAuth mount
and [released OAuth PV and claim reference](pvc-migration.md#retirement).

The 1.37.4 snap supplies CoreDNS 1.15.0, metrics-server 0.9.1, MetalLB 0.16.2,
Calico 3.29.3, registry 3.1.2 and hostpath provisioner 1.6.0. Check deployed
images separately. A snap refresh generally leaves enabled add-ons and the
CNI at their existing versions. Review each migration separately. Disabling
and re-enabling add-ons can disrupt storage or routing. MetalLB 0.16 moves
its metrics port from 7472 to 9120. Check any scrapers before updating it.
Keep [Traefik under Helm](../helm/traefik/README.md) and core ingress disabled.
For a separate [Calico upgrade](https://canonical.com/microk8s/docs/configure-cni),
preserve the existing autodetection, address ranges, VXLAN and `iptables-nft`
settings and keep the CNI manifests consistent on both nodes.

## What changed on 1 January 2027

Both nodes use the core add-on catalog shipped with snap revision `9771`.
Check for local edits before replacing a catalog. Keep a private copy outside
the active add-on directory. Updating the catalog alone leaves live pods in place.

- Metrics Server and CoreDNS kept their arguments, Services and RBAC. Verify
  `kubectl top nodes` and resolve application Services from a pod.
- MetalLB now uses `metallb-webhook-configuration` and
  `metallb-webhook-service`. Check the new controller, certificate injection
  and ready endpoints before retiring the old validation webhook. Validate
  the existing pool and advertisement with a server dry run. Verify the
  primary is the sole speaker announcing Traefik via `servicel2statuses.metallb.io`.
- Calico retained the cluster's `can-reach` address selection and IPv4
  assignment. Both nodes use the same rendered manifest. Check both the
  node DaemonSet and controller, then test cross-node traffic.
- The registry uses `Recreate` so two versions cannot write the same volume
  during an upgrade. It kept the original claim, placement and NodePort.
  Compare manifest digests before and after the change. Use the
  [Distribution 3 compatible cleanup script](cleanup.md#manual-registry-cleanup).
- The hostpath provisioner gained the bundled `patch` permission on PVs.
  Preserve the StorageClass, provisioner directory and existing PVs.

For recovery, retain the previous deployment specifications, catalog, CNI
configuration, dqlite archive and registry files outside Git. Verify the
affected component first. Before restoring registry data, stop writes and
account for images pushed after the backup. A local backup shares the
failure domain of the Pi's disk.
