# Migrate from NGINX Ingress to Traefik

This guide records the migration to Traefik and MetalLB. See the [cluster overview](cluster.md)
for the current routing configuration.

The shared node address below is historical. Before adding a worker, use the
[parallel ingress test](ingress.md) to verify a dedicated address on the LAN.

Set `PI_IP` to the node's IPv4 address without a prefix length and `TRACKER_HOST`
to the Tracker Ingress hostname in the shell you use for these commands.
The [local settings](cluster.local.example.md) are a reference and are not loaded automatically.

## Migration steps

### 1. Disable NGINX Ingress

```bash
microk8s disable ingress
```

### 2. Enable Traefik

```bash
microk8s enable traefik
```

### 3. Enable MetalLB for LoadBalancer Services

Configure a pool containing the Pi's single IP address.

```bash
microk8s enable "metallb:${PI_IP:?Set PI_IP}-${PI_IP}"
```

Apply the [Tracker Ingress](../ingress/my-portfolio-tracker-nginx-ingress.yaml) from the repository root.

```bash
kubectl apply -f ingress/my-portfolio-tracker-nginx-ingress.yaml
```

### 4. Remove the old NGINX Ingress

```bash
kubectl delete ingress nginx-ingress
```

### 5. Switch nginx-service to ClusterIP

Traefik now routes requests to Nginx. The [Nginx Service](../services/my-portfolio-tracker-nginx-service.yaml)
therefore changed from `LoadBalancer` to `ClusterIP`.

```bash
kubectl apply -f services/my-portfolio-tracker-nginx-service.yaml
```

### 6. Switch Uptime Kuma to NodePort

The [Uptime Kuma Service](../services/uptime-kuma-service.yaml) changed from
`LoadBalancer` to `NodePort` to free up the pool's only IP address for Traefik.

```bash
kubectl apply -f services/uptime-kuma-service.yaml
```

### 7. Restart MetalLB if the external IP is still pending

```bash
kubectl rollout restart deployment controller -n metallb-system
kubectl rollout restart daemonset speaker -n metallb-system
```

## Verify the migration

### Check the Traefik pod

```bash
kubectl get pods -n traefik
```

The pod should be `Running`.

### Check the Traefik Service

```bash
kubectl get svc -n traefik traefik
```

The `EXTERNAL-IP` column should match the value of `PI_IP`.

### Check the Ingress

```bash
kubectl get ingress
```

The `traefik-ingress` resource should show `traefik` in the `CLASS` column.

### Test routing

```bash
curl -H "Host: ${TRACKER_HOST:?Set TRACKER_HOST}" "http://${PI_IP:?Set PI_IP}"
```

Alternatively, open `http://<TRACKER_HOST>` in a browser using the actual hostname.

## Differences between NGINX Ingress and Traefik

| Setting | NGINX Ingress | Traefik |
|---|---|---|
| `ingressClassName` | `public` | `traefik` |
| Annotations | `nginx.ingress.kubernetes.io/*` | `traefik.ingress.kubernetes.io/*` |
| URL rewriting | `nginx.ingress.kubernetes.io/rewrite-target` | Usually unnecessary for this setup |

## Access Uptime Kuma after the migration

Look up the NodePort assigned to Uptime Kuma.

```bash
kubectl get svc -n uptime-kuma uptime-kuma-tcp
```

Open `http://<PI_IP>:<node-port>` using the node's address and the assigned port.

## Troubleshooting

### The Traefik Service has a pending external IP

Check the MetalLB pods and controller logs.

```bash
kubectl get pods -n metallb-system
kubectl logs -n metallb-system deployment/controller
```

### Ingress routing fails

Check that `ingressClassName` is set to `traefik`.

```bash
kubectl get ingress -o yaml
```

### Port forwarding fails

In this setup, Traefik listens on port 8000 for HTTP and 8443 for HTTPS.
The LoadBalancer exposes ports 80 and 443 respectively. Check the Service
for its assigned NodePorts.

```bash
kubectl get svc -n traefik traefik
```

## Future improvements

- [ ] Configure HTTPS with cert-manager.
- [ ] Add Traefik middleware for rate limiting and authentication.
- [ ] Enable the Traefik dashboard.
- [ ] Monitor Traefik with Prometheus.

## Address allocation

MetalLB assigns IP addresses to Services. Each LoadBalancer Service in this setup
needs its own address from the pool. The pool has only one address, which Traefik uses
to expose HTTP and HTTPS.
