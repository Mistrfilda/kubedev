# Optional home dashboard

This standalone Helm chart adds one static page behind the [existing Traefik controller](../../docs/traefik.md).
It does not replace the Tracker Ingress, edit any existing Service, change NodePorts,
modify the Traefik release or redirect port 80. The dashboard links to the current
LAN URLs until you explicitly switch each link. It performs no health checks.
Keep the LAN firewall in place. Local DNS alone does not restrict network access.

## Prepare on the Mac

Keep the private values file outside Git and outside the chart directory. Substitute
the real DNS suffix, current Tracker hostname and actual [NodePorts](../../docs/traefik.md#nodeport-clients).
Only use links that are safe to show to everyone able to open the dashboard.
The following example uses reserved test names and sample ports.

```yaml
domain: home.example.com
links:
  portfolio: http://tracker.example.test/
  kuma: http://node.example.test:31001/
  morris: http://node.example.test:31002/
  rabbitmq: http://node.example.test:31003/
https: []
```

From the repository root, render and inspect the dashboard. With an empty
`https` list, expect exactly one ConfigMap, Deployment, ClusterIP Service and
Ingress, all in the dedicated `home-dashboard` namespace. The preview is a
self-contained HTML file. Keep the rendered files private too.

```bash
umask 077
values="$HOME/.config/kubedev/home-dashboard.yaml"
chart=helm/home-dashboard
preview=$(mktemp -d)
helm lint "$chart" --strict -n home-dashboard -f "$values"
helm template home-dashboard "$chart" -n home-dashboard -f "$values" > "$preview/routes.yaml"
yq eval '.kind, .metadata.namespace, .metadata.name' "$preview/routes.yaml"
yq 'select(.kind == "ConfigMap").data."index.html"' "$preview/routes.yaml" > "$preview/index.html"
```

## Wildcard and first installation

1. Check the [primary and cluster context](../../docs/cluster.md#node-and-access).
   Record the existing LAN results from the [ingress checks](../../docs/ingress.md#verify-from-the-lan).
   Check for conflicting DNS records, routes, release and namespace names.
2. Obtain a matching wildcard such as `*.home.example.com` on a trusted machine.
   With [manual DNS validation](https://eff-certbot.readthedocs.io/en/stable/using.html#manual),
   publish the requested TXT value at `_acme-challenge.home.example.com`, verify it on
   the authoritative servers, finish issuance and remove only that temporary value.
   No public address record or inbound port forwarding is required.
3. Create the dedicated namespace on the primary once. Provision the TLS Secret
   separately from Helm. Keep the key out of the dashboard, Git, terminal output
   and Helm values. The following example streams it over SSH from the Mac.
   Set `PI_USER` and `PI_IP` from the [local settings](../../docs/cluster.local.example.md)
   and `CERT_DIR` to the certificate directory on the Mac. Use a verified SSH host.

```bash
# On the primary, first installation only
/snap/bin/microk8s kubectl create namespace home-dashboard
```

```bash
# On the Mac, after issuance and each renewal
set -o pipefail
kubectl -n home-dashboard create secret tls home-wildcard-tls \
  --cert="$CERT_DIR/fullchain.pem" --key="$CERT_DIR/privkey.pem" --dry-run=client -o json |
  ssh -T "$PI_USER@$PI_IP" '/snap/bin/microk8s kubectl -n home-dashboard apply --server-side -f -'
```

4. With the chart and the private values file available on the primary, run
   these commands from its checkout. Set `values` to the private file on the Pi.
   Check the dry run for unexpected resources before installing. Use Helm 3
   for this release, independently of the Traefik release.

```bash
h=(/snap/bin/microk8s helm3 -n home-dashboard)
"${h[@]}" install home-dashboard helm/home-dashboard -f "$values" --dry-run=server --hide-secret
"${h[@]}" install home-dashboard helm/home-dashboard -f "$values" --atomic --wait --timeout 3m
/snap/bin/microk8s kubectl -n home-dashboard get deployment,service,ingress,endpointslices
```

5. From the Mac, set `domain` to the configured suffix and `METALLB_IP` to the
   existing dedicated Traefik address. Verify the served page and TLS chain
   **before** adding a local DNS record. Do not bypass certificate checks.

```bash
host="dashboard.$domain"
curl -q --noproxy '*' -fsS --max-time 10 --resolve "$host:443:$METALLB_IP" \
  "https://$host/" | grep -F '<title>Domácí síť</title>'
```

6. Repeat the old HTTP and NodePort checks. Only then add a single local
   A record for `dashboard` under the suffix, pointing to the Traefik address.
   Test the normal HTTPS URL from a LAN client. Keep the old DNS entries.

## Add an alias, renew or roll back

List only the desired HTTPS aliases in `https`, for example `[kuma]`.
Each alias adds an exact host on `websecure` in the backend's namespace.
Leave the corresponding link untouched until the new endpoint works.

| Alias | Namespace | Existing HTTP backend |
|---|---|---|
| portfolio | default | nginx-service:80 |
| kuma | uptime-kuma | uptime-kuma-tcp:3001 |
| morris | default | morris-app-log-viewer:3000 |
| rabbitmq | rabbitmq-app | rabbitmq:15672 (management only) |

Traefik 3.8 loads the wildcard from the dashboard Ingress into its
[shared certificate store](https://doc.traefik.io/traefik/v3.8/reference/routing-configuration/http/tls/tls-certificates/).
SNI selects it for the other hosts. These Ingresses use no cross-namespace
Secret references. Keep the dashboard Ingress installed while using the aliases.
The wildcard only covers one label. A compromised key affects every covered name.

For each change, repeat the render checks and review the new hosts, links and
backends. On the primary use Helm 3 with the complete values file.

```bash
"${h[@]}" upgrade home-dashboard helm/home-dashboard -f "$values" --dry-run=server --hide-secret
"${h[@]}" upgrade home-dashboard helm/home-dashboard -f "$values" --atomic --wait --timeout 3m
```

Test each hostname with `curl --resolve` and local client DNS before sharing it
on the LAN. Verify redirects, login and secure cookies. Check OAuth origin validation
for Tracker and WebSockets for Kuma. Then change that entry in `links` to the new
URL and repeat the upgrade. Keep desktop, MCP and sensors on their
existing addresses until separately migrated. The old HTTP links remain unencrypted.

Monitor certificate expiry. Manual DNS validation requires a fresh challenge
at renewal. Update only the TLS Secret and verify the newly served certificate.

To back out an alias, restore the previous link, remove its name from `https`
and upgrade, or use `helm3 rollback` for this release. Remove only the new local DNS
record. To retire the whole setup, uninstall only the `home-dashboard` release
in its own namespace. The separately provisioned Secret and namespace remain.
Recheck the original HTTP and NodePort paths.
