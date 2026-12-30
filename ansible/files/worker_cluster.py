"""Read-only admission and membership checks on the MicroK8s primary."""

import ipaddress
import json
from pathlib import Path
import subprocess
import sys


LOCKS = Path("/var/snap/microk8s/current/var/lock")
PRIMARY = "kubedev.io/primary"
TRACKER = "kubedev.io/tracker-nfs"
WORKER_JOBS = {
    "php-monitoring-push-monitors", "php-harvest-download", "php-download-all-data", "php-download-dividends",
}
JOB_AFFINITY = {
    "requiredDuringSchedulingIgnoredDuringExecution": {
        "nodeSelectorTerms": [{"matchExpressions": [{"key": TRACKER, "operator": "In", "values": ["true", "jobs"]}]}],
    },
    "preferredDuringSchedulingIgnoredDuringExecution": [{
        "weight": 100,
        "preference": {"matchExpressions": [{"key": TRACKER, "operator": "In", "values": ["jobs"]}]},
    }],
}
PLACEMENT = {
    ("default", "mariadb"): PRIMARY,
    ("rabbitmq-app", "rabbitmq"): PRIMARY,
    ("uptime-kuma", "uptime-kuma"): PRIMARY,
    ("valkey", "valkey"): PRIMARY,
    ("default", "php-deployment"): TRACKER,
    ("default", "nginx-deployment"): TRACKER,
    ("default", "morris-app-log-viewer"): TRACKER,
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def check(context, primary, primary_ip, worker, worker_ip, wrapper):
    require((LOCKS / "ha-cluster").is_file() and not (LOCKS / "clustered.lock").exists()
            and not (LOCKS / "join-in-progress").exists(), "Expected an active HA control plane.")
    require((worker == "-") == (worker_ip == "-") and worker != primary and worker_ip != primary_ip,
            "Check worker identity and address.")

    def get(resource, fields, namespace=None):
        scope = ["-n", namespace] if namespace else ["-A"]
        return subprocess.check_output(
            [wrapper, "kubectl", "--context=" + context, "--request-timeout=15s",
             "get", resource, *scope, "-o", "jsonpath=" + fields],
            text=True, timeout=25, stderr=subprocess.DEVNULL,
        )

    def rows(resource, *fields, namespace=None):
        columns = '{"|"}'.join("{." + field + "}" for field in fields)
        output = get(resource, '{range .items[*]}' + columns + r'{"\n"}{end}', namespace)
        return [line.split("|") for line in output.splitlines()]

    networks = []
    for resource, fields in [("servicecidrs.networking.k8s.io", "{.items[*].spec.cidrs[*]}"),
                             ("ippools.crd.projectcalico.org", "{.items[*].spec.cidr}")]:
        ranges = [ipaddress.ip_network(cidr) for cidr in get(resource, fields, "default").split()]
        ipv4 = [net for net in ranges if net.version == 4]
        require(ipv4 and not any(net.overlaps(other) for net in ipv4 for other in networks),
                "Check Service and Calico ranges for missing or overlapping networks.")
        networks.extend(ipv4)

    nodes = rows("nodes", "metadata.name", "metadata.uid", "metadata.labels",
                 'status.addresses[?(@.type=="InternalIP")].address',
                 'status.conditions[?(@.type=="Ready")].status', "status.nodeInfo.bootID",
                 "metadata.deletionTimestamp", "spec.unschedulable", namespace="default")
    primary_uid = boot_id = ""
    addresses = set()
    for name, uid, raw_labels, internal, ready, boot, deleting, cordoned in nodes:
        labels = json.loads(raw_labels)
        ips = internal.split()
        require(not addresses.intersection(ips), "Duplicate InternalIP in the cluster.")
        addresses.update(ips)
        if name == primary:
            require(ips == [primary_ip], "Unexpected primary InternalIP.")
            primary_uid = uid
        if worker == "-":
            continue
        if name == worker or worker_ip in ips or labels.get("kubernetes.io/hostname") == worker:
            require(name == worker == labels.get("kubernetes.io/hostname") and ips == [worker_ip],
                    "Worker name or address collides with existing membership.")
            require(ready == "True" and boot and not deleting and cordoned in ("", "false")
                    and labels.get("node.kubernetes.io/microk8s-worker") == "microk8s-worker"
                    and not {PRIMARY, "node.kubernetes.io/microk8s-controlplane",
                             "node-role.kubernetes.io/control-plane", "node-role.kubernetes.io/master"} & labels.keys(),
                    "Expected a Ready and schedulable worker without control-plane roles.")
            boot_id = boot
    require(primary_uid, "Primary not found in the selected cluster.")
    if worker_ip != "-":
        addresses.add(worker_ip)
    require(not any(ipaddress.ip_address(ip) in net for ip in addresses for net in networks),
            "Node address overlaps a Service or Calico range.")
    calico = get("daemonset/calico-node", "{.status.desiredNumberScheduled} {.status.numberReady} "
                 "{.status.updatedNumberScheduled}", "kube-system")
    require(calico.split() == [str(len(nodes))] * 3, "Wait for Calico to be ready on all nodes.")

    for resource, template in [("deployments,statefulsets", "spec.template.spec"),
                               ("cronjobs.batch", "spec.jobTemplate.spec.template.spec")]:
        for namespace, name, selector, direct, affinity in rows(
                resource, "metadata.namespace", "metadata.name", template + ".nodeSelector",
                template + ".nodeName", template + ".affinity.nodeAffinity"):
            expected = PLACEMENT.get((namespace, name))
            if resource == "cronjobs.batch" and namespace == "default" and name.startswith("php-"):
                # The original selector remains valid during a staged rollout or rollback.
                if name in WORKER_JOBS and not direct and not selector and json.loads(affinity or "{}") == JOB_AFFINITY:
                    continue
                expected = TRACKER
            if expected:
                require(not direct and json.loads(selector or "{}") == {expected: "true"},
                        "Check application and CronJob node selectors before admitting workers.")
    return {"member": bool(boot_id), "boot_id": boot_id, "primary_uid": primary_uid,
            "networks": [str(net) for net in networks]}


if __name__ == "__main__":
    try:
        print(json.dumps(check(*sys.argv[1:])))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        sys.exit("Unable to read the cluster network or workload placement.")
