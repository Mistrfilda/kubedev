# kubedev

Kubernetes manifests and maintenance scripts for My Portfolio Tracker and its supporting
services on a MicroK8s cluster with a Raspberry Pi 5 primary and one worker.

- The [cluster overview](docs/cluster.md) covers networking, storage and scheduled tasks on the Pi and in Kubernetes.
- [Run Ansible from the Mac](ansible/README.md) or track the [Pi and storage roadmap](docs/ansible.md#roadmap).
- The [Raspberry Pi recovery checklist](docs/raspberry-pi-recovery.md) explains how to prepare for a board or disk failure.
- [AGENTS.md](AGENTS.md) lists the repository's coding agent skills and local checks.

## Local settings

For work on a specific installation, copy the [settings template](docs/cluster.local.example.md)
to `docs/cluster.local.md` and fill in the values locally. Git ignores the copy.
Keep credentials outside both files. The template explains the shell variables
used in the guides. Updating these notes does not reconfigure the deployment scripts
or Kubernetes manifests.

## Setup and maintenance

- [Original MicroK8s installation](docs/init.md)
- [Prepare MetalLB](docs/ingress.md), [install Traefik with Helm](helm/traefik/README.md) and [check routing](docs/traefik.md)
- [Set primary labels and verify workload placement](docs/ansible.md#workload-placement) before deploying applications
- [Prepare and test a MicroK8s worker](docs/worker.md)
- [Set up NFS on the primary Pi](docs/nfs.md) and [check Tracker volumes and permissions](docs/pvc-migration.md)
- [MicroK8s updates](docs/k8s-update.md)
- [MicroK8s certificate renewal](docs/refresh-certs.md)
- [Disk cleanup and backup retention](docs/cleanup.md)

## Applications and services

- [My Portfolio Tracker](docs/my-portfolio-tracker.md)
- [MariaDB builds and upgrades](docs/mysql.md)
- [RabbitMQ](docs/rabbitmq.md)
- [Gotenberg](docs/gotenberg.md)
- [Valkey](docs/valkey.md)
- [Uptime Kuma](docs/uptime-kuma.md)
