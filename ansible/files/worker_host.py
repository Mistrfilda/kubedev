"""Verify the worker's local MicroK8s role and LAN path without reading credentials."""

import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys


SNAP = Path("/var/snap/microk8s")


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def check_role(stage, boot, data=SNAP):
    if stage == "empty":
        require(not os.path.lexists(data) and not os.path.lexists("/snap/microk8s"),
                "Existing MicroK8s installation or data. Check both hosts before joining.")
        return
    locks = data / "current/var/lock"
    require((locks / "ha-cluster").is_file() and not (locks / "join-in-progress").exists(),
            "Expected an HA-capable snap without an interrupted join.")
    if stage == "fresh":
        require(not (locks / "clustered.lock").exists(), "Unexpected membership before joining.")
    else:
        require(stage == "member" and (locks / "clustered.lock").is_file()
                and (locks / "no-k8s-dqlite").is_file() and not (locks / "no-apiserver-proxy").exists(),
                "The local MicroK8s snap is not a worker. Inspect membership on both hosts.")
        require(boot == Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                "The worker boot ID differs from the Ready node. Check for stale membership.")


def ip_info(*args):
    return json.loads(subprocess.check_output(["ip", "-j", "-4", *args], timeout=10))


def check_network(address, primary, ranges):
    route, = ip_info("route", "get", primary)
    require(route.get("prefsrc") == address and not route.get("gateway"),
            "The route to the primary must use the selected worker address directly.")
    device, = ip_info("address", "show", "dev", route["dev"])
    subnet, = [ipaddress.ip_interface(f"{address}/{a['prefixlen']}").network
               for a in device["addr_info"] if a["local"] == address]
    require(ipaddress.ip_address(primary) in subnet and ranges
            and all(not subnet.overlaps(ipaddress.ip_network(cidr)) for cidr in ranges),
            "Check the primary and worker subnet against Service and Calico networks.")
    for port in (25000, 16443):
        with socket.create_connection((primary, port), timeout=5):
            pass
    client = http.client.HTTPConnection(primary, 32000, timeout=5)
    try:
        client.request("GET", "/v2/")
        require(client.getresponse().status == 200, "The primary registry did not respond successfully.")
    finally:
        client.close()


if __name__ == "__main__":
    try:
        stage, address, primary, boot, networks = sys.argv[1:]
        check_role(stage, boot)
        check_network(address, primary, json.loads(networks))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError, http.client.HTTPException):
        sys.exit("Check worker identity, routes, cluster-agent, API and registry connectivity.")
