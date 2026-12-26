"""Verify a MicroK8s dynamic hostpath binding without touching the filesystem."""

import re


STORAGE_ROOT = "/var/snap/microk8s/common/default-storage"


def validate_hostpath(pvc, pv, namespace, claim, node):
	"""Return the exact host path for a volume pinned only to the given node."""
	try:
		c, p = pvc["metadata"], pv["metadata"]
		cs, ps = pvc["spec"], pv["spec"]
		ref = ps["claimRef"]
		if not all(isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9.-]*", value)
		           for value in (namespace, claim, node, c["uid"], p["uid"])):
			raise ValueError("Invalid hostpath identity.")
		if (c.get("deletionTimestamp") or p.get("deletionTimestamp")
				or pvc["status"]["phase"] != "Bound" or pv["status"]["phase"] != "Bound"
				or cs["storageClassName"] != "microk8s-hostpath" or ps["storageClassName"] != cs["storageClassName"]
				or (c["namespace"], c["name"]) != (namespace, claim)
				or cs["volumeName"] != "pvc-" + c["uid"] or p["name"] != cs["volumeName"]
				or (ref["namespace"], ref["name"], ref["uid"]) != (namespace, claim, c["uid"])):
			raise ValueError("Unexpected hostpath claim or volume binding.")

		# Terms are alternatives. Refuse broader or unknown constraints, even if
		# one of the expressions happens to name the expected node.
		terms = ps["nodeAffinity"]["required"]["nodeSelectorTerms"]
		required = {"key": "kubernetes.io/hostname", "operator": "In", "values": [node]}
		if terms != [{"matchExpressions": [required]}]:
			raise ValueError("Hostpath affinity must select only the expected hostname.")
		path = f"{STORAGE_ROOT}/{namespace}-{claim}-{p['name']}"
		if ps["hostPath"]["path"] != path:
			raise ValueError("Unexpected MicroK8s hostpath directory.")
		return path
	except (TypeError, KeyError) as error:
		raise ValueError("Incomplete hostpath binding or node affinity.") from error
