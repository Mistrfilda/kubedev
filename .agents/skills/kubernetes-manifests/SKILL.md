---
name: kubernetes-manifests
description: Change or troubleshoot kubedev Kubernetes workloads, Services, Ingress, NetworkPolicies, namespaces and volumes. Trace routing, storage and deployment coverage across manifests.
---

# Kubernetes manifests

Follow [AGENTS.md](../../../AGENTS.md) for scope and checks. Use the
[cluster map](../../../docs/cluster.md) to identify the component and its namespace.
For a specific installation, check the ingress host and registry against the
[local settings](../../../AGENTS.md#local-settings) before diagnosing routing or image pulls.

## Trace the change

1. Locate the object by kind, namespace and `metadata.name`. Files in `deployment/`
   include StatefulSets. The Morris workload is in `moriss-app-log-viewer-deployment.yaml`.
   Check every YAML document when a file contains several objects.
2. Follow the workload selector to its pod labels, then the Service selector, ports
   and named or numeric target ports. Check the Ingress backend and NetworkPolicies
   wherever traffic crosses a namespace boundary.
3. Check what the matching `scripts/deploy-*.sh` actually applies. Report any changed
   resource that needs a separate rollout. Never assume a directory-wide apply is safe.
4. For images, check Linux ARM64 support and distinguish the registry address used
   on the build machine from the address used by the node. Keep resource requests,
   startup probes and rollout strategy realistic for a single node.

## Routing and access

- The [Tracker Ingress](../../../ingress/my-portfolio-tracker-nginx-ingress.yaml)
  uses Traefik despite its filename. Follow `nginx-service:80` through Nginx to
  `php-service:9000`. The FastCGI configuration lives in the application checkout.
- When moving PHP, move its Service with the pods and check cross-namespace DNS for
  Nginx and the database. Review [MariaDB upgrades](../../../scripts/upgrade-mariadb.sh)
  and [deployment checks](../../../scripts/deploy-mariadb.sh). Both target `default`
  and depend on finding the Tracker workloads there.
- [Valkey](../../../docs/valkey.md) accepts clients from `default` on TCP 6379
  through its [NetworkPolicy](../../../networkpolicies/valkey-network-policy.yaml).
  Include PHP, scheduled tasks and consumers when changing client namespaces.
- Keep [Gotenberg](../../../docs/gotenberg.md) and Valkey internal. For NodePort
  changes, check whether the port is pinned in Git or assigned by the cluster.
  Verify dependent clients and monitors before replacing a Service.

## Storage

- Check [primary placement](../../../docs/ansible.md#workload-placement) and
  `tools/test-placement.py`. Use the default first-consumer class for new local
  claims. Keep bound PVCs and the RabbitMQ claim template intact.
- Trace each mount through its volume name and claim to the PVC in the pod's namespace.
  RabbitMQ creates a claim from its StatefulSet template. PHP and Morris share the log
  claim, while Nginx uses a different one. Preserve the existing spelling of `puppeter`.
- For authorized diagnostics, check the PVC's `spec.volumeName`, the PV's `claimRef`,
  storage class, reclaim policy and host path. The static PV names in Git have been
  misleading on this node. A selector alone does not establish a binding.
- Treat a proposed claim replacement, path change or deletion as a data migration.
  Establish the actual data source, backup and recovery path before proceeding.
  Preserve OAuth keys and existing state during routine rollouts.

For an authorized rollout, verify the affected workload's readiness, Service endpoints
and bound claims. For Tracker changes, also check the [release sequence](../tracker-rollout/SKILL.md).
