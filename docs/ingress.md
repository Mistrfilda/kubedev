# Test and migrate the Traefik address

Check [the current routing](cluster.md#routing-and-services) first. If the
original Traefik Service already has the dedicated load balancer address and
the node IP in `spec.externalIPs`, skip the trial and follow the
[DNS handover](#dns-handover-and-rollback).

Use [ingress.yml](../ansible/ingress.yml) on the single primary before adding a
worker. The test exposes the existing Traefik routes on a second LAN address.
Keep DNS and `pi_metallb_ip` on the original address throughout the test.

Both temporary resources use the name `kubedev-ingress-test`.

- An `IPAddressPool` in `metallb-system` holds just the candidate address with
  `autoAssign: false`. The existing cluster-wide `L2Advertisement` covers the pool.
- A `LoadBalancer` Service in `traefik` uses the existing Traefik Service's
  selector and allocates no new NodePorts.

**Pause `site.yml` and `primary.yml` during the trial.** Their add-on checks
expect one pool matching the private inventory.

## Preview and apply

Reserve an unused private IPv4 address on the same LAN, outside DHCP. Check
node and gateway addresses, reservations and static assignments, including
offline devices. A silent ping alone cannot establish that an address is free.

On the Mac, set `CANDIDATE_IP` to that address and `TRACKER_HOST` to the current
[Tracker Ingress](../ingress/my-portfolio-tracker-nginx-ingress.yaml) hostname
without a scheme or port. The play checks that the Mac resolves the hostname
to the original IPv4 address only and that the route returns HTTP 200.
Run from the repository root in the same shell.

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ingress=(ansible-playbook -i "$inventory" ansible/ingress.yml
  -e "pi_ingress_candidate=${CANDIDATE_IP:?Set CANDIDATE_IP}"
  -e "pi_tracker_hostname=${TRACKER_HOST:?Set TRACKER_HOST}")
probe=(curl -q --noproxy '*' --max-time 10 --silent --show-error --fail
  --output /dev/null --write-out '%{http_code}\n')
"${probe[@]}" "http://$TRACKER_HOST/robots.txt"
"${ingress[@]}" --check
```

The play checks the current DNS answer and HTTP response from the Mac.
The Pi checks the Service and pool inventory and requires ARP resolution to
fail for a new candidate. The preview sends the planned objects to the API
with `--dry-run=server`. Expect `changed=2` on the first preview. These checks
cannot verify that the Wi-Fi network will deliver traffic to the new address.

Review the preview, replace `pi_a` with the primary alias and apply. The play
waits for the assigned IP and checks HTTP from the Mac. Repeat the preview
to check for zero pending changes.

```bash
"${ingress[@]}" -e pi_prepare_ingress=pi_a
"${ingress[@]}" --check
```

## Verify from the LAN

After creation, the play checks the assigned address and requests `/robots.txt`
from the Mac using the original hostname. Repeat the check after a few minutes,
especially when the Pi uses [Wi-Fi](https://metallb.io/troubleshooting/).
Expect HTTP 200 through both normal DNS and the candidate address.

```bash
"${probe[@]}" "http://$TRACKER_HOST/robots.txt"
"${probe[@]}" --resolve "$TRACKER_HOST:80:$CANDIDATE_IP" "http://$TRACKER_HOST/robots.txt"
```

If both routes work, [migrate the existing Service](#migrate-the-existing-service).
**Keep the successful trial running.** Never point DNS at the temporary Service.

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

## Abandon a trial

Only use these commands if the trial failed or you decide against migration.
Keep the same inputs. If only the pool was created, the play can remove it
or resume the test. Stop if the ownership check fails and inspect the resources
before retrying.

```bash
"${ingress[@]}" -e pi_ingress_state=absent --check
"${ingress[@]}" -e pi_ingress_state=absent -e pi_prepare_ingress=pi_a
"${ingress[@]}" -e pi_ingress_state=absent --check
"${probe[@]}" "http://$TRACKER_HOST/robots.txt"
```

Confirm zero pending removals and HTTP 200 on the original route.

## Migrate the existing Service

Run [ingress-migrate.yml](../ansible/ingress-migrate.yml) on the single primary
with the successful trial still in place. Keep `pi_metallb_ip` and the only
IPv4 DNS answer for Tracker set to the node address. Use the same shell and
inputs as the trial.

```bash
migrate=(ansible-playbook -i "$inventory" ansible/ingress-migrate.yml
  -e "pi_ingress_candidate=${CANDIDATE_IP:?Set CANDIDATE_IP}"
  -e "pi_tracker_hostname=${TRACKER_HOST:?Set TRACKER_HOST}")
"${migrate[@]}" --check
```

The migration releases the verified trial Service and pool, moves the existing
`traefik/traefik` Service to the candidate and leaves one default MetalLB pool
for it. Only the node labeled `kubedev.io/primary=true` can announce the address.
The candidate may briefly stop responding while the Service takes it over.

The original node address stays reachable through `spec.externalIPs`. Kubernetes
1.36 [deprecates this field](https://kubernetes.io/blog/2026/05/14/kubernetes-v1-36-deprecation-and-removal-of-service-externalips/).
Use it only during the DNS transition. If admission
rejects it, stop and leave the admission policy in place.

After reviewing the preview, substitute the primary alias for `pi_a`.

```bash
"${migrate[@]}" -e pi_migrate_ingress=pi_a
```

Repeat [both LAN checks](#verify-from-the-lan). Confirm HTTP 200 on both
addresses and verify DNS still resolves to the node. If a step fails, inspect
the Service and pools before retrying. Do not run the trial play again.

Only after verification, set `pi_metallb_ip` in the private inventory to the
candidate and check the add-ons.

```bash
ansible-playbook -i "$inventory" ansible/primary.yml --check
```

This phase leaves DNS and worker membership unchanged. Schedule the DNS move separately.

## DNS handover and rollback

On the Mac, set `PI_IP` to the node address, `CANDIDATE_IP` to the dedicated
Traefik address, `GATEWAY_IP` to the UniFi gateway and `TRACKER_HOST` to the
existing hostname. Run these checks before and after the change. Both direct
routes must return HTTP 200. The gateway and a normal request should initially
use the node address, then the dedicated address.

```bash
for address in "$PI_IP" "$CANDIDATE_IP"; do
  curl -q --noproxy '*' --max-time 10 -fsS -o /dev/null -w '%{http_code}\n' \
    --resolve "$TRACKER_HOST:80:$address" "http://$TRACKER_HOST/robots.txt"
done
dig +short "@$GATEWAY_IP" "$TRACKER_HOST" A
curl -q --noproxy '*' --max-time 10 -fsS -o /dev/null -w '%{remote_ip} %{http_code}\n' \
  "http://$TRACKER_HOST/robots.txt"
```

In UniFi **Client Devices**, open the Pi's settings. Disable only **Local DNS
Record** for Tracker. Leave **Fixed IP Address** and all NodePorts unchanged.
Immediately create a standalone **Host (A)** record for the same hostname
pointing to the dedicated address. Keep only one record active at a time.

Keep the node address in `spec.externalIPs` while clients refresh their caches.
Verify Tracker login, fresh sensor writes and display reads, and Uptime Kuma
monitors. Remove the alias only after verification, before the
[worker checks](ansible.md#before-admitting-the-first-worker).

**Rollback while the alias is active.** Remove the new standalone record, then
restore the original **Local DNS Record** on the Pi. Repeat the checks and
confirm the gateway and normal requests use the node address again.
