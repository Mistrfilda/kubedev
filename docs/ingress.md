# Traefik and MetalLB on the primary Pi

The standalone local DNS A record for the [Tracker Ingress](../ingress/my-portfolio-tracker-nginx-ingress.yaml)
hostname points to the dedicated IPv4 address of the `traefik/traefik`
LoadBalancer Service. The temporary node alias has been removed.
Keep SSH, the registry and NodePort clients such as
[Uptime Kuma](uptime-kuma.md) on the node address.

## Restore and verify the address

1. Reserve one unused address on the LAN outside DHCP, distinct from every
   node and the gateway. Check static assignments and offline devices too.
   Set `pi_metallb_ip` in the [private inventory](ansible.md#inventory-and-ownership).
2. Follow the [primary setup](ansible.md#prepare-the-primary) on a fresh Pi.
   Ansible prepares Helm 3 and MetalLB. Verify the single MetalLB pool matches
   the reserved address. Leave the MicroK8s core ingress add-on disabled.
3. On the primary, [install or verify Traefik manually](../helm/traefik/README.md).
   Check the [controller and Service](traefik.md#trace-a-request) for the dedicated
   address, with no `spec.externalIPs` alias or transition label.
4. Once the registry is ready, run [placement](ansible.md#workload-placement)
   separately. After labeling the primary, it restricts the single default
   MicroK8s `L2Advertisement` to `kubedev.io/primary=true`. It stops on
   custom settings, extra advertisements or additional pools.
5. On the Mac, repeat these previews from the repository root. Expect
   `changed=0` for both. Recheck after changes to the add-ons or Helm release.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/primary.yml --check
ansible-playbook -i "$inventory" ansible/placement.yml --check
```

## Verify from the LAN

After restoring Tracker, set `TRACKER_HOST` to the Ingress hostname,
`METALLB_IP` to the dedicated address and `GATEWAY_IP` to the UniFi gateway.
Check DNS directly and compare a normal request with one that bypasses DNS
while preserving the hostname.

```bash
dig +short "@$GATEWAY_IP" "$TRACKER_HOST" A
probe=(curl -q --noproxy '*' --max-time 10 -fsS -o /dev/null
  -w '%{remote_ip} %{http_code}\n')
"${probe[@]}" "http://$TRACKER_HOST/robots.txt"
"${probe[@]}" --resolve "$TRACKER_HOST:80:$METALLB_IP" "http://$TRACKER_HOST/robots.txt"
```

Expect a single DNS answer and HTTP 200 on the dedicated address in both
requests. Verify login, fresh sensor writes and display reads. Check the
[assigned NodePorts](traefik.md#nodeport-clients) against Uptime Kuma and
other clients after recreating Services.

## Optional Wi-Fi workaround

If the MetalLB address works briefly and then stops answering ARP over Wi-Fi,
consider the [MetalLB workaround](https://metallb.io/troubleshooting/).
On the Pi, use `ip link show dev wlanX` with the actual interface name and
record whether `PROMISC` is already set. In the private inventory, set
`pi_metallb_wifi_interface` on the primary host only. Choose the Wi-Fi
interface carrying the node's current `InternalIP`.

On the Mac, preview [ingress-wifi.yml](../ansible/ingress-wifi.yml), then
apply with the primary alias and repeat the preview.

```bash
ansible-playbook -i "$inventory" ansible/ingress-wifi.yml --check
ansible-playbook -i "$inventory" ansible/ingress-wifi.yml -e pi_prepare_wifi=pi_a
ansible-playbook -i "$inventory" ansible/ingress-wifi.yml --check
```

The play enables promiscuous mode immediately without restarting networking
or capturing packets. It installs the root-owned NetworkManager dispatcher
`/etc/NetworkManager/dispatcher.d/90-kubedev-metallb` with mode `0755`. On
`up` and `dhcp4-change`, it reapplies the flag only on the selected interface
with the expected node IP. With the variable set, `primary.yml` and `site.yml`
also restore this configuration. Repeat the [LAN checks](#verify-from-the-lan)
after a few minutes.

To roll back, remove the inventory variable, then remove the managed
dispatcher on the Pi. Only if the flag was previously off and no other
service needs it, run `sudo ip link set dev wlanX promisc off` on that
interface. Check the flag and LAN access again.
