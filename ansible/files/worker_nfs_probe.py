"""Use only a newly provisioned RWX claim for test writes. Never read key contents."""

import json
import re
import secrets
import subprocess
import sys
import time


CLAIM = "roundtrip"
LABEL = "kubedev.io/nfs-probe"
SHARE = "/srv/kubedev-nfs"
OAUTH = "/srv/kubedev-oauth"
OAUTH_CHECK = """
awk '$5=="/oauth" && $6 ~ /(^|,)ro(,|$)/ {found=1} END {exit !found}' /proc/self/mountinfo
test "$(stat -c '%u:%g:%a' /oauth)" = 33:33:700
for key in private.key public.key encryption.key; do
    f=/oauth/$key
    test ! -L "$f" && test -f "$f" && test -s "$f" && test -r "$f" || exit 1
    test "$(stat -c '%u:%g:%a' "$f")" = 33:33:600
done
"""


def require(ok):
    if not ok:
        raise ValueError("Unexpected NFS probe state")


def pods(primary, worker, server, image):
    """Use a private fixture inside the new claim, with the application identities."""
    def task(name, uid, gid, script, root=False, readonly=False, oauth=False):
        mounts = [{"name": "scratch", "mountPath": "/fixture", "readOnly": readonly}]
        if not root:
            mounts[0]["subPath"] = "work"
        if oauth:
            mounts.append({"name": "oauth", "mountPath": "/oauth", "readOnly": True})
        return {
            "name": name, "image": image, "command": ["/bin/sh", "-ec"], "args": [script],
            "volumeMounts": mounts,
            "securityContext": {"runAsUser": uid, "runAsGroup": gid, "runAsNonRoot": True,
                                "readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]}},
            "resources": {"requests": {"cpu": "5m", "memory": "4Mi"}, "limits": {"cpu": "100m", "memory": "32Mi"}},
        }

    def pod(node, containers, oauth=False):
        volumes = [{"name": "scratch", "persistentVolumeClaim": {"claimName": CLAIM}}]
        if oauth:
            volumes.append({"name": "oauth", "nfs": {"server": server, "path": OAUTH, "readOnly": True}})
        return {"nodeSelector": {"kubernetes.io/hostname": node}, "automountServiceAccountToken": False,
                "enableServiceLinks": False, "restartPolicy": "Never", "activeDeadlineSeconds": 180,
                "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
                "volumes": volumes, "initContainers": containers[:-1], "containers": containers[-1:]}

    # The CSI directory belongs to 65534:65534. Create group-specific disposable
    # subdirectories as its owner, without changing its mode, ownership or ACLs.
    return {
        "start": pod(primary, [
            task("php-dir", 65534, 33, "mkdir -m 0775 /fixture/work /fixture/work/php", root=True),
            task("nginx-dir", 65534, 101, "mkdir -m 0775 /fixture/work/nginx", root=True),
            task("write", 33, 33, "umask 022; echo primary > /fixture/php/start"),
        ]),
        "worker": pod(worker, [
            task("php", 33, 33, OAUTH_CHECK + """
grep -Fxq primary /fixture/php/start
echo worker > /fixture/php/new
chmod 0644 /fixture/php/new
mv /fixture/php/new /fixture/php/response
""", oauth=True),
            task("nginx", 101, 101, "umask 022; echo nginx > /fixture/nginx/test"),
            task("morris", 100, 100, "grep -Fxq worker /fixture/php/response", readonly=True),
        ], oauth=True),
        "finish": pod(primary, [
            task("confirm", 33, 33, "grep -Fxq worker /fixture/php/response; grep -Fxq nginx /fixture/nginx/test",
                 readonly=True),
            task("clean", 65534, 65534, """
cd /fixture/work
rm php/start php/response nginx/test
rmdir php nginx
cd ..
rmdir work
""", root=True),
        ]),
    }


def check_volume(pv, namespace, uid, server, phase):
    spec = pv["spec"]
    ref = spec["claimRef"]
    csi = spec["csi"]
    attrs = csi["volumeAttributes"]
    require(pv["metadata"]["name"] == "pvc-" + uid and not pv["metadata"].get("deletionTimestamp")
            and pv["status"]["phase"] == phase and spec["persistentVolumeReclaimPolicy"] == "Retain"
            and spec["storageClassName"] == "nfs-shared"
            and (ref["namespace"], ref["name"], ref["uid"]) == (namespace, CLAIM, uid)
            and csi["driver"] == "nfs.csi.k8s.io" and attrs["server"] == server
            and attrs["share"] == SHARE and attrs["subdir"] == "pvc-" + uid)


def run(kube, primary, worker, server, image):
    token = secrets.token_hex(10)
    namespace = "kubedev-nfs-" + token
    labels = {LABEL: token}

    def create(kind, name, spec=None):
        metadata = {"name": name, "labels": labels}
        obj = {"apiVersion": "v1", "kind": kind, "metadata": metadata}
        if spec is not None:
            metadata["namespace"] = namespace
            obj["spec"] = spec
        return json.loads(kube("create", "-f", "-", "-o", "json", body=obj))["metadata"]["uid"]

    def get(resource):
        return json.loads(kube("get", resource, "-n", namespace, "-o", "json"))

    def wait(resource, phase, uid):
        for _ in range(75):
            obj = get(resource)
            require(obj["metadata"]["uid"] == uid and not obj["metadata"].get("deletionTimestamp"))
            if obj["status"]["phase"] == phase:
                return obj
            require(obj["status"]["phase"] in ("Pending", "Running", "Bound"))
            time.sleep(3)
        raise TimeoutError

    def delete(path, obj):
        meta = obj["metadata"]
        kube("delete", "--raw=/api/v1/" + path, "-f", "-", body={
            "apiVersion": "v1", "kind": "DeleteOptions",
            "preconditions": {"uid": meta["uid"], "resourceVersion": meta["resourceVersion"]},
        })

    stage = "namespace creation"
    try:
        ns_uid = create("Namespace", namespace)
        stage = "new claim binding"
        uid = create("PersistentVolumeClaim", CLAIM, {"storageClassName": "nfs-shared", "accessModes": ["ReadWriteMany"],
                                                      "resources": {"requests": {"storage": "64Mi"}}})
        require(re.fullmatch(r"[a-f0-9-]{36}", uid))
        name = "pvc-" + uid
        claim = wait("pvc/" + CLAIM, "Bound", uid)
        require(claim["spec"]["volumeName"] == name and claim["spec"]["storageClassName"] == "nfs-shared")
        pv = get("pv/" + name)
        check_volume(pv, namespace, uid, server, "Bound")
        for stage, spec in pods(primary, worker, server, image).items():
            pod = wait("pod/" + stage, "Succeeded", create("Pod", stage, spec))
            require(pod["spec"]["nodeName"] == spec["nodeSelector"]["kubernetes.io/hostname"])

        stage = "isolated namespace cleanup"
        ns = get("namespace/" + namespace)
        require(ns["metadata"]["uid"] == ns_uid and ns["metadata"]["labels"][LABEL] == token)
        require(not kube("get", "pods,services,pvc,deployments,statefulsets,daemonsets,jobs,cronjobs",
                         "-n", namespace, "-l", LABEL + "!=" + token, "-o", "name"))
        delete("namespaces/" + namespace, ns)
        stage = "test volume cleanup"
        released = wait("pv/" + name, "Released", pv["metadata"]["uid"])
        check_volume(released, namespace, uid, server, "Released")
        delete("persistentvolumes/" + name, released)
        return name
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Check {namespace} after failure during {stage}.") from error


if __name__ == "__main__":
    def kubectl(*args, body=None):
        return subprocess.run(
            ["/snap/bin/microk8s", "kubectl", "--context=" + sys.argv[1], "--request-timeout=20s", *args],
            text=True, capture_output=True, check=True, timeout=30, input=json.dumps(body) if body else None,
        ).stdout.strip()

    try:
        print(run(kubectl, *sys.argv[2:]))
    except RuntimeError as error:
        sys.exit(str(error))
