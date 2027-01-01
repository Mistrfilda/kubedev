# MicroK8s on Raspberry Pi

The [MicroK8s upgrade](k8s-update.md) and add-on versions were verified on
1 January 2027. Hardware, OS and storage details date from December 2026.
Both Pis use [console boot](../ansible/README.md#run-the-pis-as-headless-servers)
and [Kubernetes Dashboard](ansible.md#retire-kubernetes-dashboard) was removed
on 31 December 2026. Before making a change, compare the current state of
the node with the relevant manifest. The
[original setup guide](init.md) covers an older version of MicroK8s. If you need to
replace the board or drive, see the [recovery checklist](raspberry-pi-recovery.md).

## Node and access

| Component | Verified configuration |
|---|---|
| Hardware | Two ARM64 Raspberry Pi 5 boards, each with 8 GB RAM and one NVMe drive |
| Operating system | Debian 13.8 Trixie, Pi kernel `6.18.65+rpt-rpi-2712`, `/boot/firmware` on VFAT, `/` on ext4, cgroups v2 |
| Kubernetes | One control plane and one worker, MicroK8s 1.37.4, `1.37/stable` channel, containerd |
| Networking | Calico 3.29.3, CoreDNS 1.15.0, MetalLB 0.16.2 and Traefik 3.8.3 |
| System add-ons | Metrics Server 0.9.1 and hostpath provisioner 1.6.0 |
| Registry | Distribution 3.1.2 on the primary. The build machine and workloads use its LAN address on port 32000. |

Keep network details, SSH access, checkout paths and local endpoints in
`docs/cluster.local.md` using the [settings template](cluster.local.example.md).
Connect to the primary and change to its repository root before running the checks below.

In a non-interactive SSH session, `microk8s` may be missing from `PATH`. Run these
read-only commands on the Pi. Check the current context before running scripts
that rely on the default namespace.

```bash
git rev-parse --short HEAD
/snap/bin/microk8s status
/snap/bin/microk8s kubectl config current-context
/snap/bin/microk8s kubectl get nodes
/snap/bin/microk8s kubectl get deployments,statefulsets,services,ingresses -A
/snap/bin/microk8s kubectl -n default get cronjobs
```

## Routing and services

The Pi's 6.18.65 kernel lacks the legacy `ip_tables` module. MicroK8s runs
kube-proxy with `--proxy-mode=nftables` in
`/var/snap/microk8s/current/args/kube-proxy`. Calico uses `iptables-nft`
for its own rules. In this cluster [nftables mode](https://kubernetes.io/docs/reference/networking/virtual-ips/#nftables-proxy-mode)
does not expose NodePorts on loopback. Check the registry at
`http://<primary-lan-ip>:32000/v2/` from the primary and each new worker.

The [manual Helm procedure](../helm/traefik/README.md) manages the `traefik`
release in the `traefik` namespace after Ansible prepares Helm 3 and MetalLB.
Use [Helm and Kubernetes](traefik.md#trace-a-request) to check the installed version.
MetalLB assigns its pool's single dedicated address to Traefik. Only the
primary announces it. The standalone DNS record for Tracker points to this
address. The temporary node alias has been removed. SSH, the registry and
existing NodePort clients such as Uptime Kuma continue using the node address.
See the [ingress guide](ingress.md) for recovery and LAN checks.

The [Ingress](../ingress/my-portfolio-tracker-nginx-ingress.yaml) routes requests
for the Tracker hostname to Nginx through `nginx-service:80`.
Nginx forwards PHP requests to `php-service:9000`. The `my-portfolio-tracker`
repository contains the Nginx configuration and builds both images.

| Namespace | Components and dependencies |
|---|---|
| `default` | [Tracker](my-portfolio-tracker.md), its CronJobs and consumers, [MariaDB](mysql.md) and the Morris log viewer |
| `rabbitmq-app` | [RabbitMQ](rabbitmq.md) and its management interface |
| `valkey` | [Valkey](valkey.md) stores the cache in DB 0 and sessions in DB 1. The [NetworkPolicy](../networkpolicies/valkey-network-policy.yaml) allows clients from `default`. |
| `gotenberg` | [Gotenberg](gotenberg.md) renders PDFs and screenshots inside the cluster. It prefers a worker and can run on the primary. |
| `uptime-kuma` | [Uptime Kuma](uptime-kuma.md) monitors services and consumers. |
| `traefik`, `metallb-system` | Ingress controller and IP allocation for LoadBalancer Services |
| `container-registry`, `kube-system` | Registry, DNS, metrics-server and hostpath provisioner |

The cluster assigns NodePorts to RabbitMQ, Morris and Uptime Kuma. After restoring
a Service, check its ports in the Services listing and verify the clients and monitors
that depend on it.

## Workload placement

The [primary placement play](ansible.md#workload-placement) labels the Pi,
restricts MetalLB announcements to the primary and pins the registry add-on.
MariaDB, RabbitMQ, Uptime Kuma, Valkey and the registry
require `kubedev.io/primary=true`. The primary also has `kubedev.io/tracker-nfs=true`
for Tracker web, Morris and all 17 job templates. Monitoring, Harvest, the full
data import and dividends prefer a [verified worker](worker.md#move-selected-tracker-jobs)
with `kubedev.io/tracker-nfs=jobs` once their templates are deployed. The other
templates still require `true`. Local services and MetalLB announcements
stay on the primary.

## Data storage

After the Tracker migration and cleanup on 26 December 2026, eight PVCs remained
bound. Four use `microk8s-hostpath`, the default storage class. Their data is under
`/var/snap/microk8s/common/default-storage/` on the same NVMe drive as the OS.
The static PVs `mariadb-pv`, `my-pt-log-pv` and `uptime-kuma-pv` defined in
[volumes/](../volumes/) were unbound (`Available`). A backup of only `/mnt/data`,
`/mnt/logs` and `/mnt/kuma` would have missed the data these services used.
The four bound hostpath PVs have required affinity to the primary hostname.
For fresh installs, use dynamic `microk8s-hostpath` with `WaitForFirstConsumer`.
Do not apply the historical static PVs or replace existing bound claims.

| PVC | Purpose | Reclaim policy of the bound PV |
|---|---|---|
| `default/mariadb-pvc` | MariaDB database | `Retain` |
| `rabbitmq-app/rabbitmq-data-rabbitmq-0` | RabbitMQ data in a PVC created from the StatefulSet template | `Delete` |
| `uptime-kuma/uptime-kuma-pvc` | Monitoring state | `Delete` |
| `container-registry/registry-claim` | Local images | `Delete` |

The [NFS pilot](nfs.md) added the NFS CSI driver in `kube-system` and the
`nfs-shared` StorageClass. Both test pods ran on the primary. The test namespace,
PV and directory have been removed.

The [Tracker migration](pvc-migration.md) added four active PVCs in `default`.
All use `Retain`. The [original OAuth PV](pvc-migration.md#retirement) is
intentionally `Released` with `Retain`. Keep its claim reference and directory intact.

| Active claim | Capacity | Storage |
|---|---|---|
| `my-pt-nginx-log-nfs` | 3 GiB | Nginx logs, `nfs-shared`, RWX |
| `my-pt-log-nfs` | 3 GiB | PHP, Morris and all Tracker job templates, `nfs-shared`, RWX |
| `my-pt-puppeter-nfs` | 1 GiB | PHP and 15 job templates, `nfs-shared`, RWX |
| `my-pt-oauth-nfs` | 1 GiB | PHP only, static NFS PV, read-only export and mounts |

The three dynamic claims have separate CSI subdirectories. The static PV uses
`spec.nfs.path`. Both exports and the retained OAuth volume use the same NVMe drive.
The primary and the [verified worker](nfs.md#verify-a-worker) have access.
The worker still depends on the primary's disk. Verify all four paths when planning backups.

Before a backup or restore, find the PV in the `VOLUME` column for the relevant PVC.
Verify that the PV points back to the same claim name and namespace.

```bash
/snap/bin/microk8s kubectl get pvc -A
/snap/bin/microk8s kubectl get pv -o custom-columns=PV:.metadata.name,NS:.spec.claimRef.namespace,PVC:.spec.claimRef.name,POLICY:.spec.persistentVolumeReclaimPolicy,PATH:.spec.hostPath.path,CSI:.spec.csi.volumeAttributes.subdir,NFS:.spec.nfs.path
```

With the [Delete reclaim policy](https://kubernetes.io/docs/concepts/storage/persistent-volumes/#delete),
deleting a PVC can also delete its data. Even `Retain` cannot protect against drive failure.

## Scheduled tasks on the Pi

Use [Ansible](ansible.md#prepare-host-maintenance) to manage three tasks in the
deployment user's crontab on the primary Pi (`Europe/Prague`). Keep one entry per task.

- Every five minutes, `scripts/consumers-monitoring.sh` checks the Tracker consumers.
- At 03:00, the private script configured as `pi_vps_downloader` downloads VPS backups.
- At 04:00, [backup retention](cleanup.md#database-backups) removes old backups from the downloader's directory.

[Registry cleanup](cleanup.md) runs manually. The application's scheduled jobs are
defined separately in [cronjobs/](../cronjobs/).
