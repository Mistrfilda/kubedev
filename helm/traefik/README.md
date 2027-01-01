# Traefik with MicroK8s Helm 3

Run these commands in Bash at the repository root on the primary Pi. Use the
[official chart](https://github.com/traefik/traefik-helm-chart/tree/v43.4.0)
and [local values](values.yaml) for release `traefik` in namespace `traefik`.
Chart `43.4.0` runs Traefik `v3.8.3` on Kubernetes 1.30 or later.
Ansible [prepares Helm and MetalLB](../../docs/ansible.md#prepare-primary-add-ons)
and verifies an existing controller. Install it before [placement](../../docs/ansible.md#workload-placement).

Keep the core ingress add-on disabled. The older community add-on can still
report Traefik as enabled by detecting its Deployment. **Do not run
`microk8s disable traefik`** on that installation. It uninstalls this release.

## Check the target

Verify the host, checkout, MicroK8s context and namespace. Check the single
reserved [MetalLB address](../../docs/ingress.md) against the private inventory.
Set `METALLB_IP` in this session to that address. Keep it out of Git. On upgrades
record the last deployed revision, existing Service UID, address, ClusterIP,
NodePorts and selectors privately. Stop on an unexpected owner or a second
ingress controller.

```bash
hostname -s
git rev-parse --short HEAD
/snap/bin/microk8s kubectl config current-context
k=(/snap/bin/microk8s kubectl --context microk8s -n traefik)
h=(/snap/bin/microk8s helm3 --kube-context microk8s --namespace traefik)
"${k[@]}" get nodes
"${k[@]}" get ingressclass
"${k[@]}" get ingress -A
"${k[@]}" get ipaddresspools.metallb.io -A
"${h[@]}" list --all
```

For an existing release also check `"${h[@]}" history traefik` and
`"${k[@]}" get service/traefik deployment/traefik`. Tracker uses a standard
[Ingress](../../ingress/my-portfolio-tracker-nginx-ingress.yaml) on the `web`
entry point. Keep the existing default class, ports 80 and 443 and dedicated
address. The dashboard, CRD provider and Gateway API are unused. Review any
custom routes, middleware and TLS resources before changing those settings.

## Preview and deploy

The archive digest comes from the [official index](https://traefik.github.io/charts/index.yaml).
Refresh the pin and digest together when changing versions. Keep the rendered
configuration private. Stop at any download, checksum or preview failure.

```bash
chart_dir=$(mktemp -d)
chart="$chart_dir/traefik-43.4.0.tgz"
curl -q -fsSL --proto '=https' -o "$chart" \
  https://traefik.github.io/charts/traefik/traefik-43.4.0.tgz
printf '%s  %s\n' 5a76c662e184b27149eb920fdefe45a1cc32f8bd564fbaa5b861f5112daa9233 "$chart" | sha256sum --check
values=(-f helm/traefik/values.yaml --skip-crds --set-string "service.spec.loadBalancerIP=${METALLB_IP:?}")
"${h[@]}" template traefik "$chart" --kube-version 1.36.2 "${values[@]}"
```

**Existing release.** Review the preview before the second command. A server
dry run cannot guarantee that every change will apply. A major upgrade also
warrants an internal test as described below.

```bash
"${h[@]}" upgrade traefik "$chart" --reset-values "${values[@]}" --dry-run=server --hide-secret
"${h[@]}" upgrade traefik "$chart" --reset-values "${values[@]}" --atomic --wait --timeout 4m
```

**Fresh installation only.** Confirm the name is free and the pool is ready.

```bash
"${h[@]}" install traefik "$chart" --create-namespace "${values[@]}" --atomic --wait --timeout 4m
```

**Internal test for a major upgrade.** Use a disposable namespace and a
distinct release name. With the production class already installed, use the
same values file without the MetalLB override. Set `service.spec.type=ClusterIP`,
`service.spec.externalTrafficPolicy=null`, `ingressClass.enabled=false` and
`providers.kubernetesIngress.namespaces[0]=default`. Keep publishedService
disabled. Check that the render creates no new class, host ports or NodePorts.
Compare requests through both Services using the Tracker Host header, including
the redirect to login and a request with an unknown host. Uninstall only the
test release. Verify ownership and contents before deleting its namespace.

## Verify and recover

```bash
"${h[@]}" history traefik
"${k[@]}" rollout status deployment/traefik --timeout=90s
"${k[@]}" get service/traefik
"${k[@]}" get endpointslices -l kubernetes.io/service-name=traefik
```

Compare the saved network settings and run the [LAN checks](../../docs/ingress.md#verify-from-the-lan).
Verify login, fresh device reads and writes, Kuma and the absence of new
Endpoints warnings. Repeat the primary and placement previews on the Mac.
If Helm fails, check history first. It may have already rolled back.

### Returning to an earlier revision

Set `REVISION` to the verified good revision from Helm history. For a v3
revision using the standard Ingress only, skip to the Helm rollback command.

**Before returning to v2 (revision 1)**, restore the old API definitions.
On 2027-01-01 we removed the internal `traefik-dashboard` IngressRoute and
all nine empty `traefik.containo.us` CRDs after verifying the upgrade to v3.
Helm rollback does not reinstall these CRDs. Keep the backup private on the
primary. Check its location and the current definitions before restoring.

```bash
ROLLBACK_DIR="$HOME/.local/state/kubedev/traefik-v2-20270101"
"${k[@]}" get crd -o name | awk '/\.traefik\.containo\.us$/'
```

An empty result is expected after cleanup. Use the following commands only
when all nine definitions are absent. For partial recovery, compare each
definition first and restore only missing ones. Stop if validation fails or
any definition fails to become established.

```bash
"${k[@]}" create --dry-run=server -f "${ROLLBACK_DIR:?}/crds.json" &&
  "${k[@]}" create -f "$ROLLBACK_DIR/crds.json" &&
  "${k[@]}" wait --for=condition=Established --timeout=60s -f "$ROLLBACK_DIR/crds.json"
```

**Helm rollback** applies to both v2 and v3.

```bash
"${h[@]}" rollback traefik "${REVISION:?}" --wait --timeout 4m
```

Revision 1 used an address pinned outside Helm. Confirm the dedicated address
and re-pin it if necessary. Its dashboard route came from a post-install and
post-upgrade hook. To restore that internal route after a v2 rollback, verify
it is absent and use `"${k[@]}" create -f "$ROLLBACK_DIR/v2-dashboard-hook.yaml"`.
Repeat the routing checks before considering recovery complete.
