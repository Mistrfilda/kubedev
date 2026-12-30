Gotenberg
-----

Gotenberg renders screenshots and PDFs from HTML for internal applications.
The [Deployment](../deployment/gotenberg-deployment.yaml) prefers nodes with
`node.kubernetes.io/microk8s-worker=microk8s-worker`. It uses temporary
storage and needs no Tracker NFS label. The primary can still run the pod.
There is one replica, so a failed node can interrupt rendering until a
replacement becomes ready.

The [Service](../services/gotenberg-service.yaml) stays internal to the
cluster in the `gotenberg` namespace.

The in-cluster endpoint is:

```text
http://gotenberg.gotenberg.svc.cluster.local:3000
```

For a full deployment, run the script from the repository root on the Pi. Check the checkout
path in the script against your [local settings](cluster.local.example.md).

```shell
bash scripts/deploy-gotenberg.sh
```

For a placement change, preview and patch only the pod template's node
affinity. Keep the existing Service, image, probes and resource limits.
Verify the rollout, scheduled node and ready Service endpoint on the Pi.

```shell
microk8s kubectl --namespace gotenberg rollout status deployment/gotenberg --timeout=180s
microk8s kubectl --namespace gotenberg get pods -l app=gotenberg -o wide
microk8s kubectl --namespace gotenberg get endpointslices -l kubernetes.io/service-name=gotenberg
```

From the primary's PHP pod, check `/health` through the Service DNS name.
Post a small self-contained `index.html` as the multipart field `files` to
`/forms/chromium/convert/html` and `/forms/chromium/screenshot/html`.
Use `format=png` for screenshots. Check the HTTP status, content type and
PDF or PNG signature. Use synthetic HTML without external resources.

For a separate local health check, run the port forward on the Pi and
use a second terminal on the same host for the request.

```shell
microk8s kubectl --namespace gotenberg port-forward service/gotenberg 3000:3000
curl http://127.0.0.1:3000/health
```
