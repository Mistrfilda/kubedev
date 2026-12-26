#!/usr/bin/env python3
"""Read-only checks for local MariaDB maintenance on a MicroK8s host."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from hostpath import validate_hostpath


def check(args):
	microk8s = args.microk8s or shutil.which("microk8s") or "/snap/bin/microk8s"

	def get(resource, output):
		return subprocess.check_output([
			microk8s, "kubectl", "--context=microk8s", "--namespace=default",
			"get", resource, "-o", output,
		], text=True)

	def fields(resource, *paths, many=False):
		# Project only the required fields. Pod and StatefulSet JSON may contain credentials.
		template = r'{"\t"}'.join("{" + path + "}" for path in paths) + r'{"\n"}'
		if many:
			template = "{range .items[*]}" + template + "{end}"
		rows = [line.split("\t") for line in get(resource, "jsonpath=" + template).splitlines()]
		if any(len(row) != len(paths) for row in rows) or (not many and len(rows) != 1):
			raise ValueError("Invalid Kubernetes response.")
		return rows if many else rows[0]

	host = subprocess.check_output(["hostname", "-s"], text=True).strip()
	nodes = fields("nodes", ".metadata.name", ".metadata.uid", r".metadata.labels.kubernetes\.io/hostname",
	               r".metadata.labels.kubedev\.io/primary", ".metadata.deletionTimestamp",
	               '.status.conditions[?(@.type=="Ready")].status', ".spec.unschedulable", many=True)
	owners = [row for row in nodes if host in (row[0], row[2])]
	if len(owners) != 1 or owners[0][0] != host or owners[0][2] != host or not owners[0][1] or owners[0][4]:
		raise ValueError("Local hostname must match one live node and its hostname label.")
	if owners[0][5] != "True" or owners[0][6] not in ("", "false"):
		raise ValueError("MariaDB requires a Ready, schedulable storage owner.")

	pvc = json.loads(get("pvc/mariadb-pvc", "json"))
	pv = json.loads(get("pv/" + pvc["spec"]["volumeName"], "json"))
	path = Path(validate_hostpath(pvc, pv, "default", "mariadb-pvc", host))
	if path.resolve() != path or path.is_symlink() or not path.parent.is_dir():
		raise ValueError("MariaDB hostpath must be a real local path without symlinks.")
	if not path.is_dir() and (path.exists() or not args.allow_missing):
		raise ValueError("MariaDB data directory is missing or invalid.")

	volume = '.volumes[?(@.name=="mariadb-storage")].persistentVolumeClaim.claimName'
	mount = '.containers[?(@.name=="mariadb")].volumeMounts[?(@.name=="mariadb-storage")].mountPath'
	template = ".spec.template.spec"
	uid, replicas, selector, claim, directory = fields(
		"statefulset/mariadb", ".metadata.uid", ".spec.replicas", template + r".nodeSelector.kubedev\.io/primary",
		template + volume, template + mount,
	)
	if not uid or replicas not in ("0", "1") or claim != "mariadb-pvc" or directory != "/var/lib/mysql":
		raise ValueError("Unexpected MariaDB StatefulSet or storage mount.")
	if selector not in ("", "true") or ((args.require_primary or selector)
			and [row[0] for row in nodes if row[3] == "true"] != [host]):
		raise ValueError("The MariaDB host must be the unique kubedev.io/primary=true node.")

	pods = fields("pods", ".metadata.name", ".spec.nodeName", ".spec.volumes[*].persistentVolumeClaim.claimName",
	              ".metadata.ownerReferences[*].uid", ".spec" + volume, ".spec" + mount, many=True)
	found = False
	for name, node, claims, owner, claim, directory in pods:
		if name == "mariadb-0":
			if node != host or owner != uid or claim != "mariadb-pvc" or directory != "/var/lib/mysql":
				raise ValueError("MariaDB pod ownership, scheduling or mount does not match the local volume.")
			found = True
		elif "mariadb-pvc" in claims.split():
			raise ValueError("Another pod references mariadb-pvc.")
	if args.pod == "running" and (not found or replicas != "1"):
		raise ValueError("Expected the existing MariaDB pod.")
	if args.pod == "stopped" and (found or replicas != "0"):
		raise ValueError("MariaDB must be stopped before accessing its files.")
	return pv["metadata"]["name"], pv["metadata"]["uid"], pvc["metadata"]["uid"], owners[0][1], str(path)


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--microk8s")
	parser.add_argument("--require-primary", action="store_true")
	parser.add_argument("--pod", choices=["running", "optional", "stopped"], default="running")
	parser.add_argument("--allow-missing", action="store_true", help="Allow a missing directory during interrupted recovery.")
	parser.add_argument("--print-identity", action="store_true", help=argparse.SUPPRESS)
	try:
		options = parser.parse_args()
		identity = check(options)
	except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError) as error:
		sys.exit(f"MariaDB storage validation failed: {error}")
	if options.print_identity:
		print(*identity, sep="\t")
	else:
		print("MariaDB storage ownership verified.")
