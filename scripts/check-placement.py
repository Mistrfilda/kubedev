#!/usr/bin/env python3
"""Check scheduling prerequisites without creating or changing any resources."""

import argparse
import json
import subprocess
import sys

from hostpath import validate_hostpath

PRIMARY = "kubedev.io/primary"
TRACKER = "kubedev.io/tracker-nfs"
CLAIMS = {
    "registry": ("container-registry", "registry-claim"),
    "mariadb": ("default", "mariadb-pvc"),
    "rabbitmq": ("rabbitmq-app", "rabbitmq-data-rabbitmq-0"),
    "uptime-kuma": ("uptime-kuma", "uptime-kuma-pvc"),
}


def check_node(nodes, host, prepare, metallb_ip=None):
    local = [n for n in nodes if n["metadata"]["name"] == host]
    if len(local) != 1:
        raise ValueError("Expected one local Kubernetes node.")
    current = local[0]
    meta = current["metadata"]
    labels = meta["labels"]
    if prepare and "node.kubernetes.io/exclude-from-external-load-balancers" in labels:
        raise ValueError("The primary is excluded from external load balancers.")
    if metallb_ip and any(a["address"] == metallb_ip for n in nodes
                          for a in n["status"]["addresses"] if a["type"] == "InternalIP"):
        raise ValueError("The MetalLB address belongs to a node.")
    if (labels.get("kubernetes.io/hostname") != host or meta.get("deletionTimestamp")
            or current["spec"].get("unschedulable")
            or not any(c["type"] == "Ready" and c["status"] == "True" for c in current["status"]["conditions"])):
        raise ValueError("The primary must be Ready, schedulable and match its hostname.")
    for node in nodes:
        if node is current:
            continue
        other = node["metadata"]["labels"]
        if other.get("kubernetes.io/hostname") == host or other.get(PRIMARY) == "true":
            raise ValueError("Another node has the primary label or the primary hostname.")
        if other.get(TRACKER) in ("true", "jobs"):
            worker = node["metadata"]
            addresses = [a["address"] for a in node["status"].get("addresses", []) if a["type"] == "InternalIP"]
            if (len(addresses) != 1 or not worker.get("uid") or worker.get("deletionTimestamp")
                    or other.get("node.kubernetes.io/microk8s-worker") != "microk8s-worker"
                    or {PRIMARY, "node.kubernetes.io/microk8s-controlplane",
                        "node-role.kubernetes.io/control-plane", "node-role.kubernetes.io/master"} & other.keys()
                    or other.get("kubernetes.io/hostname") != worker["name"]
                    or worker.get("annotations", {}).get("kubedev.io/nfs-verified")
                    != f"{worker['uid']}:{addresses[0]}"):
                raise ValueError("Tracker worker lacks a matching NFS verification. Check ansible/worker-nfs.yml.")
    required = (PRIMARY, TRACKER) if prepare else (PRIMARY,)
    if any(labels.get(key, "true" if prepare else None) != "true" for key in required):
        raise ValueError("Check the primary labels with ansible/placement.yml.")
    return labels


def check_class(classes):
    # RabbitMQ inherits the default from the cluster. Two defaults are ambiguous.
    markers = ("storageclass.kubernetes.io/is-default-class", "storageclass.beta.kubernetes.io/is-default-class")
    defaults = [sc for sc in classes
                if any(sc["metadata"].get("annotations", {}).get(key) == "true" for key in markers)]
    if (len(defaults) != 1 or defaults[0]["metadata"]["name"] != "microk8s-hostpath"
            or defaults[0]["metadata"].get("deletionTimestamp")
            or defaults[0]["provisioner"] != "microk8s.io/hostpath"
            or defaults[0]["volumeBindingMode"] != "WaitForFirstConsumer"):
        raise ValueError("Require microk8s-hostpath with WaitForFirstConsumer as the only default.")


def check_claim(get, service, host):
    namespace, name = CLAIMS[service]
    claim = get("pvc/" + name, namespace, optional=True)
    if claim is None:
        if service == "registry" or get("statefulset/" + service, namespace, "name", optional=True):
            raise ValueError(f"{service}: missing claim for an existing workload.")
        return
    if claim["status"]["phase"] == "Pending" and service != "registry":
        # A fresh claim can bind only after the selected pod is scheduled.
        spec = claim["spec"]
        if (spec.get("storageClassName") == "microk8s-hostpath" and not spec.get("selector")
                and not spec.get("volumeName") and not claim["metadata"].get("deletionTimestamp")
                and claim["metadata"].get("annotations", {}).get("volume.kubernetes.io/selected-node", host) == host
                and not get("statefulset/" + service, namespace, "name", optional=True)):
            return
        raise ValueError(f"{service}: unexpected pending claim.")
    if claim["status"]["phase"] != "Bound" or not claim["spec"].get("volumeName"):
        raise ValueError(f"{service}: expected a bound hostpath claim.")
    pv = get("pv/" + claim["spec"]["volumeName"])
    validate_hostpath(claim, pv, namespace, name, host)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["prepare", "tracker", "morris", "valkey", "rabbitmq", "uptime-kuma"])
    parser.add_argument("--context", default="microk8s")
    parser.add_argument("--microk8s", default="microk8s")
    parser.add_argument("--metallb-ip")
    args = parser.parse_args()
    base = [args.microk8s, "kubectl"]

    def read(*cmd):
        return subprocess.check_output(base + list(cmd), text=True, timeout=25).strip()

    def get(resource, namespace="default", output="json", optional=False):
        result = read("--context=" + args.context, "--request-timeout=15s", "-n", namespace,
                      "get", resource, *(["--ignore-not-found"] if optional else []), "-o", output)
        if optional and not result:
            return None
        return json.loads(result) if output == "json" else result

    active = read("config", "view", "--minify", "-o", "jsonpath={.current-context}/{.contexts[0].context.namespace}")
    if active not in (args.context + "/", args.context + "/default"):
        raise ValueError("Unexpected Kubernetes context or namespace.")
    host = subprocess.check_output(["hostname", "-s"], text=True).strip()
    prepare = args.target == "prepare"
    labels = check_node(get("nodes")["items"], host, prepare, args.metallb_ip)
    if args.target in ("tracker", "morris") and labels.get(TRACKER) != "true":
        raise ValueError("No verified Tracker NFS node. Check ansible/placement.yml.")
    if prepare or args.target in CLAIMS:
        check_class(get("storageclasses")["items"])
        for service in (CLAIMS if prepare else [args.target]):
            check_claim(get, service, host)
    if prepare:
        if any(key not in labels for key in (PRIMARY, TRACKER)):
            print("label-primary")
        # Inspect only the add-on fields needed for a selector-only patch.
        template = "jsonpath={.spec.template.spec.volumes[*].persistentVolumeClaim.claimName}|{.spec.template.spec.nodeSelector}"
        claim, selectors = get("deployment/registry", "container-registry", template).split("|")
        labels = json.loads(selectors or "{}")
        if claim != "registry-claim" or labels not in ({}, {PRIMARY: "true"}):
            raise ValueError("Unexpected registry volume or node selector.")
        if PRIMARY not in labels:
            print("pin-registry")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Placement check failed: {error}")
