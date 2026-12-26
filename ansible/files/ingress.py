"""Plan a single-node ingress trial or its handover. Never write to Kubernetes."""

import ipaddress
import json
import subprocess
import sys
import time


NAME = "kubedev-ingress-test"
OWNER = "kubedev.io/ingress-trial"
TRANSITION = "kubedev.io/ingress-transition"
METALLB = "metallb-system"
TRAEFIK = "traefik"
PRIMARY_ONLY = {"nodeSelectors": [{"matchLabels": {"kubedev.io/primary": "true"}}]}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(*args):
    result = subprocess.run(args, capture_output=True, check=True, timeout=25)
    return json.loads(result.stdout)


def check_lan(primary, candidate):
    target = ipaddress.IPv4Address(candidate)
    interfaces = read("ip", "-j", "-4", "address", "show")
    addresses = [(nic["ifname"], a) for nic in interfaces for a in nic["addr_info"]]
    require(not any(a["local"] == candidate for _, a in addresses), "Candidate already assigned locally.")
    matches = [(dev, a["prefixlen"]) for dev, a in addresses if a["local"] == primary]
    require(len(matches) == 1, "Expected one LAN interface for the primary.")
    device, prefix = matches[0]
    subnet = ipaddress.ip_network(f"{primary}/{prefix}", strict=False)
    require(target in subnet and target not in (subnet.network_address, subnet.broadcast_address),
            "Expected a host address on the primary LAN.")
    routes = read("ip", "-j", "-4", "route", "show", "default")
    require(not any(r.get("gateway") == candidate for r in routes), "Candidate is a gateway.")
    return device


def check_neighbor(device, candidate):
    # Even a host that ignores ICMP normally answers ARP. Require positive evidence
    # of failed resolution instead of treating ping errors as an unused address.
    def neighbors():
        return read("ip", "-j", "neigh", "show", "to", candidate, "dev", device)

    require(not any(n.get("lladdr") for n in neighbors()), "Candidate has a cached LAN neighbor.")
    result = subprocess.run(["ping", "-n", "-I", device, "-c", "3", "-W", "1", candidate],
                            capture_output=True, timeout=10)
    require(result.returncode == 1, "Candidate replied or the probe failed.")
    for _ in range(5):
        rows = neighbors()
        if len(rows) == 1 and rows[0].get("state") == ["FAILED"] and not rows[0].get("lladdr"):
            return
        time.sleep(1)
    raise ValueError("Could not rule out a LAN neighbor.")


def metadata(namespace, original):
    return {"name": NAME, "namespace": namespace, "labels": {OWNER: original["metadata"]["uid"]}}


def resources(original, candidate):
    spec = original["spec"]
    ports = [{k: p[k] for k in ("name", "port", "protocol", "targetPort")} for p in spec["ports"]]
    require(sorted((p["name"], p["port"], p["protocol"]) for p in ports) ==
            [("web", 80, "TCP"), ("websecure", 443, "TCP")] and spec.get("selector"),
            "Unexpected Traefik ports or selector.")
    pool = {
        "apiVersion": "metallb.io/v1beta1", "kind": "IPAddressPool",
        "metadata": metadata(METALLB, original),
        "spec": {"addresses": [candidate + "/32"], "autoAssign": False},
    }
    service = {
        "apiVersion": "v1", "kind": "Service", "metadata": metadata(TRAEFIK, original),
        # This installation runs MetalLB 0.13 with a single IPv4 address per Service.
        "spec": {"type": "LoadBalancer", "loadBalancerIP": candidate, "allocateLoadBalancerNodePorts": False,
                 "externalTrafficPolicy": "Cluster", "selector": spec["selector"], "ports": ports},
    }
    return pool, service


def owned(actual, expected):
    meta = actual["metadata"]
    spec = actual["spec"]
    require(meta.get("labels", {}).get(OWNER) == expected["metadata"]["labels"][OWNER]
            and not meta.get("deletionTimestamp") and not meta.get("ownerReferences")
            and not spec.get("externalIPs") and not spec.get("loadBalancerClass")
            and all(spec.get(k) == v for k, v in expected["spec"].items()),
            "Refusing an unowned or changed trial resource.")


def migration(get, old, target, original, pool, ad, trial_pool, trial_service):
    """Keep the original Service, its NodePorts and the node address throughout the handover."""
    spec = original["spec"]
    assigned = [a.get("ip") for a in original["status"]["loadBalancer"]["ingress"]]
    marker = original["metadata"].get("labels", {}).get(TRANSITION)
    old_range, new_range = f"{old}-{old}", f"{target}-{target}"
    ranges = pool["spec"]["addresses"]
    require(pool["metadata"]["name"] == "default-addresspool" and pool["spec"].get("autoAssign", True)
            and ad["metadata"]["name"] == "default-advertise-all-pools"
            and not any(obj["metadata"].get("deletionTimestamp") for obj in (pool, ad))
            and (ad.get("spec") or {}) in ({}, PRIMARY_ONLY), "Unexpected MicroK8s pool or advertisement.")
    require(spec.get("externalTrafficPolicy") == "Cluster" and not spec.get("loadBalancerClass")
            and not any(k.startswith(("metallb.io/", "metallb.universe.tf/"))
                        for k in original["metadata"].get("annotations", {})),
            "Check address overrides on the original Service.")
    if marker is None:
        require(trial_service and trial_pool and not spec.get("externalIPs")
                and spec.get("loadBalancerIP") in (None, old), "Start from a successful parallel test.")
    else:
        require(marker == target and spec.get("externalIPs") == [old],
                "Another address transition is in progress.")
    require(assigned == [spec.get("loadBalancerIP", old)] and assigned[0] in (old, target),
            "Wait for the requested Traefik address before retrying.")
    require(ranges in ([old_range], [old_range, new_range], [new_range])
            and (assigned[0] == old and old_range in ranges or assigned[0] == target and new_range in ranges)
            and (not trial_pool or ranges == [old_range]), "Unexpected address handover state.")
    if trial_service:
        require([i.get("ip") for i in trial_service["status"]["loadBalancer"]["ingress"]] == [target],
                "Trial address has not been assigned.")
        slices = get("endpointslices.discovery.k8s.io")

        def ready(name):
            return {e["targetRef"]["uid"] for item in slices if item["metadata"]["namespace"] == TRAEFIK
                    and item["metadata"]["labels"].get("kubernetes.io/service-name") == name
                    for e in item.get("endpoints", []) if e.get("conditions", {}).get("ready") is True}

        require(ready(TRAEFIK) and ready(TRAEFIK) == ready(NAME), "Traefik endpoints differ.")

    steps = []

    def step(title, kind, obj, changes=None):
        meta = obj["metadata"]
        entry = {"title": title, "namespace": meta["namespace"], "resource": kind + "/" + meta["name"],
                 "uid": meta["uid"]}
        if changes:
            # A merge patch with the original immutable UID cannot modify a replacement.
            changes.setdefault("metadata", {})["uid"] = meta["uid"]
            entry["patch"] = changes
        steps.append(entry)

    if marker is None:
        step("Keep the node address during DNS transition", "service", original,
             {"metadata": {"labels": {TRANSITION: target}}, "spec": {"externalIPs": [old]}})
    if not ad.get("spec"):
        step("Restrict announcements to the primary", "l2advertisement.metallb.io", ad,
             {"spec": PRIMARY_ONLY})
    if trial_service:
        step("Release the trial Service", "service", trial_service)
    if trial_pool:
        step("Release the trial pool", "ipaddresspool.metallb.io", trial_pool)
    if ranges == [old_range]:
        step("Extend the original pool", "ipaddresspool.metallb.io", pool,
             {"spec": {"addresses": [old_range, new_range]}})
    if assigned == [old]:
        step("Assign the dedicated address to Traefik", "service", original,
             {"spec": {"loadBalancerIP": target}})
    if ranges != [new_range]:
        step("Keep only the dedicated address in MetalLB", "ipaddresspool.metallb.io", pool,
             {"spec": {"addresses": [new_range]}})
        steps[-1]["verify_before"] = True
    return {"steps": steps, "trial_pool": bool(trial_pool), "trial_service": bool(trial_service)}


def plan(get, node_name, current, candidate, host, state):
    nodes = get("nodes")
    require(len(nodes) == 1 and nodes[0]["metadata"]["name"] == node_name
            and nodes[0]["metadata"].get("labels", {}).get("kubedev.io/primary") == "true",
            "Expected a single labeled primary.")
    addresses = [a["address"] for a in nodes[0]["status"]["addresses"] if a["type"] == "InternalIP"]
    if state == "migrate":
        require(len(addresses) == 1 and current in (candidate, addresses[0])
                and "node.kubernetes.io/exclude-from-external-load-balancers" not in nodes[0]["metadata"]["labels"],
                "Check the primary address and eligibility for MetalLB.")
        current = addresses[0]
    require(current in addresses and candidate not in addresses, "Expected the original shared node address.")
    device = check_lan(current, candidate)
    rules = get("ingress/traefik-ingress", "default")[0]["spec"]
    require(rules.get("ingressClassName") == TRAEFIK and any(
        rule.get("host") == host and any(
            p["backend"].get("service", {}) == {"name": "nginx-service", "port": {"number": 80}}
            for p in rule["http"]["paths"]) for rule in rules["rules"]),
        "Tracker host or backend mismatch.")
    ads = get("l2advertisements.metallb.io")
    require(len(ads) == 1 and ads[0]["metadata"]["namespace"] == METALLB
            and (state == "migrate" or not ads[0].get("spec")), "Unexpected L2 advertisements.")

    services = {(s["metadata"]["namespace"], s["metadata"]["name"]): s for s in get("services")}
    existing_service = services.pop((TRAEFIK, NAME), None)
    original = services.pop((TRAEFIK, TRAEFIK))
    require(original["spec"]["type"] == "LoadBalancer" and not original["metadata"].get("deletionTimestamp"),
            "Check the live Traefik address.")
    for service in services.values():
        spec = service["spec"]
        assigned = service.get("status", {}).get("loadBalancer", {}).get("ingress", [])
        require(spec["type"] != "LoadBalancer"
                and candidate not in spec.get("externalIPs", []) + spec.get("clusterIPs", [])
                and spec.get("loadBalancerIP") != candidate and not any(i.get("ip") == candidate for i in assigned),
                "Check for conflicting Services.")
    pools = {(p["metadata"]["namespace"], p["metadata"]["name"]): p for p in get("ipaddresspools.metallb.io")}
    existing_pool = pools.pop((METALLB, NAME), None)
    require(len(pools) == 1 and next(iter(pools))[0] == METALLB, "Unexpected number of MetalLB pools.")
    default_pool = next(iter(pools.values()))
    pool, service = resources(original, candidate)
    if existing_pool:
        owned(existing_pool, pool)
    if existing_service:
        require(existing_pool, "Trial Service has no trial pool.")
        owned(existing_service, service)
        require(all(a.get("ip") == candidate for a in existing_service.get("status", {}).get(
            "loadBalancer", {}).get("ingress", [])), "Trial Service has an unexpected address.")

    if state == "migrate":
        return migration(get, current, candidate, original, default_pool, ads[0], existing_pool, existing_service)

    require(default_pool["spec"]["addresses"] == [f"{current}-{current}"]
            and original["status"]["loadBalancer"]["ingress"][0]["ip"] == current
            and TRANSITION not in original["metadata"].get("labels", {}),
            "Trial is only available before the address migration.")
    steps = [(pool, existing_pool), (service, existing_service)]
    if state == "absent":
        return {r["kind"]: r for r, actual in reversed(steps) if actual}
    require(state == "present", "Unknown operation.")
    if not existing_service:
        check_neighbor(device, candidate)
    return {r["kind"]: r for r, actual in steps if not actual}


if __name__ == "__main__":
    def get(resource, namespace=None):
        scope = ["-n", namespace] if namespace else ["-A"]
        data = read("/snap/bin/microk8s", "kubectl", "--context=" + sys.argv[1], "--request-timeout=15s",
                    "get", resource, *scope, "-o", "json")
        return data["items"] if not namespace else [data]

    try:
        print(json.dumps(plan(get, *sys.argv[2:])))
    except ValueError as error:
        sys.exit(f"Ingress check failed: {error}")
    except (KeyError, IndexError, TypeError, OSError, subprocess.SubprocessError):
        sys.exit("Ingress check failed: Unexpected cluster data or failed read-only command.")
