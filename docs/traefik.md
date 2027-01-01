# Traefik routing checks

Manage the `traefik` release in the `traefik` namespace with
[`microk8s helm3`](../helm/traefik/README.md) on the primary. The target is
chart `43.4.0` with Traefik `v3.8.3`. Tracker uses a standard Kubernetes Ingress
with Nginx behind it. The [chart values](../helm/traefik/values.yaml) leave the
Traefik CRD provider, Gateway API and dashboard disabled. For address allocation
and DNS, follow the [ingress guide](ingress.md).

**Keep the existing release during upgrades.** On installations that used the
community add-on, `microk8s status` may still report `traefik` as enabled because
it detects the Deployment. Running `microk8s disable traefik` would uninstall the
same Helm release. Keep the separate core ingress add-on disabled.

## Trace a request

On the primary, confirm the [cluster context](cluster.md#node-and-access)
and inspect the controller, Service and backend endpoints.

```bash
/snap/bin/microk8s helm3 list -n traefik
/snap/bin/microk8s kubectl -n metallb-system get pods
/snap/bin/microk8s kubectl get ingressclass traefik
/snap/bin/microk8s kubectl -n traefik get deployment/traefik service/traefik
/snap/bin/microk8s kubectl -n traefik get endpointslices -l kubernetes.io/service-name=traefik
/snap/bin/microk8s kubectl -n default get ingress/traefik-ingress
/snap/bin/microk8s kubectl -n default get endpointslices -l 'kubernetes.io/service-name in (nginx-service,php-service)'
```

- Compare the installed chart and app version with the intended release.
  The Traefik Deployment should be ready and have a ready Service endpoint.
  The Service exposes `web` on port 80 and `websecure` on port 443 and should
  show the dedicated MetalLB address as `EXTERNAL-IP`.
- The [Tracker Ingress](../ingress/my-portfolio-tracker-nginx-ingress.yaml)
  uses class `traefik`. Its HTTP route uses the
  [Nginx ClusterIP Service](../services/my-portfolio-tracker-nginx-service.yaml)
  on port 80. Nginx sends PHP requests to
  [php-service](../services/my-portfolio-tracker-php-service.yaml) on port 9000.
- If the address is pending, check the [pool and placement](ingress.md#restore-and-verify-the-address).
  If the address is assigned but unreachable, compare the [LAN probes](ingress.md#verify-from-the-lan).

## NodePort clients

Check the assigned ports on the primary, especially after recreating a Service.

```bash
/snap/bin/microk8s kubectl -n uptime-kuma get service/uptime-kuma-tcp
/snap/bin/microk8s kubectl -n container-registry get service/registry
```

Open [Uptime Kuma](uptime-kuma.md) at `http://<PI_IP>:<node-port>/dashboard`.
Use the node address for registry access and check any monitor that depends
on a dynamically assigned port.

## Future improvements

- [ ] Configure HTTPS with cert-manager.
- [ ] Add Traefik middleware for rate limiting and authentication.
- [ ] Enable the Traefik dashboard.
- [ ] Monitor Traefik with Prometheus.
