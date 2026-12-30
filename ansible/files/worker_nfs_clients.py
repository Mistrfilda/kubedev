"""Restrict a managed NFS allowlist to known nodes and one verified join."""

import ipaddress
import json
import sys


PROOF = "kubedev.io/nfs-verified"
TRACKER = "kubedev.io/tracker-nfs"
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def clients(nodes, primary, address, workers, selected):
    expected = {**workers, primary: address}
    known = {node["metadata"]["name"]: node for node in nodes}
    if (len(known) != len(nodes) or primary in workers or len(set(expected.values())) != len(expected)
            or primary not in known or (selected and (selected not in workers or selected not in known))):
        raise ValueError("Missing selected node")
    allowed = [address]
    result = {"nodes": sorted("node/" + name for name in known)}
    for name, node in known.items():
        meta = node["metadata"]
        labels = meta["labels"]
        ips = [a["address"] for a in node["status"]["addresses"] if a["type"] == "InternalIP"]
        if (ips != [expected.get(name)] or labels.get("kubernetes.io/hostname") != name
                or meta.get("deletionTimestamp") or not any(ipaddress.IPv4Address(ips[0]) in net for net in PRIVATE)):
            raise ValueError("Unexpected NFS node")
        if name == primary:
            if len(nodes) > 1 and labels.get("kubedev.io/primary") != "true":
                raise ValueError("Missing primary label")
            continue
        ip = ips[0]
        uid = meta["uid"]
        proof = meta.get("annotations", {}).get(PROOF)
        if (labels.get("node.kubernetes.io/microk8s-worker") != "microk8s-worker"
                or {"kubedev.io/primary", "node.kubernetes.io/microk8s-controlplane",
                    "node-role.kubernetes.io/control-plane", "node-role.kubernetes.io/master"} & labels.keys()
                or not uid or proof not in (None, f"{uid}:{ip}")
                or (TRACKER in labels and (not proof or labels[TRACKER] not in ("true", "jobs")))):
            raise ValueError("Conflicting NFS worker")
        if proof or name == selected:
            allowed.append(ip)
        if name == selected:
            if (node["spec"].get("unschedulable")
                    or not any(c["type"] == "Ready" and c["status"] == "True" for c in node["status"]["conditions"])):
                raise ValueError("Worker unavailable")
            result.update(worker=name, ip=ip, uid=uid, verified=bool(proof), tracker=labels.get(TRACKER))
    result["clients"] = [address, *sorted(allowed[1:])]
    return result


if __name__ == "__main__":
    print(json.dumps(clients(**json.load(sys.stdin))))
