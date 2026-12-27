"""Run from the verified primary via worker-test.yml. Never forward kubectl output."""

import ipaddress
import json
import re
import secrets
import subprocess
import sys
import time


# Run the CLI without php.ini or the Tracker entrypoint. Resolve the new Service
# and use its DNS name for both requests. Allow time for DNS and endpoint updates.
CLIENT = r'''
[, $host, $expected] = $argv;
$url = "http://$host:3000";
for ($i = 0; $i < 15; $i++) {
    if (gethostbyname($host) === $expected) {
        $ctx = stream_context_create(["http" => ["timeout" => 3, "follow_location" => 0]]);
        $health = @file_get_contents("$url/health", false, $ctx);
        if ((json_decode($health, true)["status"] ?? null) === "up") break;
    }
    sleep(2);
}
if ($i === 15) exit(1);
$body = "--probe\r\nContent-Disposition: form-data; name=\"files\"; filename=\"index.html\"\r\n"
      . "Content-Type: text/html\r\n\r\n<!doctype html><p>worker test</p>\r\n--probe--\r\n";
$ctx = stream_context_create(["http" => [
    "method" => "POST", "timeout" => 40, "follow_location" => 0,
    "header" => "Content-Type: multipart/form-data; boundary=probe", "content" => $body
]]);
$pdf = @file_get_contents("$url/forms/chromium/convert/html", false, $ctx);
exit(substr($pdf, 0, 5) === "%PDF-" ? 0 : 2);
'''


def tracker_image(kube, registry):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*:32000", registry):
        raise ValueError
    container = '.containers[?(@.name=="php-container")].image'
    image = kube("get", "deployment/php-deployment", "-n", "default", "-o",
                 "jsonpath={.spec.template.spec" + container + "}")
    if not re.fullmatch(re.escape(registry) + r"/my-portfolio-tracker-php:\w[\w.-]{0,127}", image, re.ASCII):
        raise ValueError
    running = kube("get", "pods", "-n", "default", "-l", "app=my-pt-php-app",
                   "--field-selector=status.phase=Running", "-o",
                   "jsonpath={range .items[*]}{.spec" + container + "}"
                   r'{" "}{.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}')
    if image + " True" not in running.splitlines():
        raise ValueError
    return image


def pod(node, image, command=None, pull="IfNotPresent"):
    container = {
        "name": "probe", "image": image, "imagePullPolicy": pull,
        "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
    }
    spec = {
        "nodeSelector": {"kubernetes.io/hostname": node},
        "automountServiceAccountToken": False, "enableServiceLinks": False,
        "restartPolicy": "Never", "activeDeadlineSeconds": 420,
        "containers": [container],
    }
    if command:
        container["command"] = ["php", "-n", "-r"]
        container["args"] = command
        container["securityContext"].update(runAsUser=65534, readOnlyRootFilesystem=True)
        container["resources"] = {"limits": {"cpu": "250m", "memory": "96Mi"}}
    else:
        container["readinessProbe"] = {"httpGet": {"path": "/health", "port": 3000}, "periodSeconds": 3}
        container["resources"] = {"requests": {"cpu": "100m", "memory": "256Mi"},
                                  "limits": {"cpu": "1", "memory": "1Gi"}}
        container["volumeMounts"] = [{"name": "tmp", "mountPath": "/tmp"}]
        spec["volumes"] = [{"name": "tmp", "emptyDir": {}}]
    return spec


def wait_pod(kube, namespace, name, uid, node, server=False):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        status = kube("get", "pod/" + name, "-n", namespace, "-o",
                      'jsonpath={.metadata.uid}/{.spec.nodeName}/{.status.phase}/'
                      '{.status.conditions[?(@.type=="Ready")].status}')
        actual, assigned, phase, ready = status.split("/")
        if uid != actual or (assigned and assigned != node) or phase == "Failed":
            raise ValueError
        if assigned == node and ((phase == "Running" and ready == "True") if server else phase == "Succeeded"):
            return
        time.sleep(3)
    raise TimeoutError


def cleanup(kube, namespace, uid, labels):
    current = json.loads(kube("get", "namespace/" + namespace, "-o", "json"))["metadata"]
    if current["uid"] != uid or not labels.items() <= current["labels"].items():
        raise ValueError
    if kube("get", "pods,services,pvc,deployments,statefulsets,daemonsets,jobs,cronjobs", "-n", namespace,
            "-l", "kubedev.io/worker-test!=" + labels["kubedev.io/worker-test"], "-o", "name"):
        raise ValueError
    # Guard the DELETE itself against replacement or relabeling after the read.
    kube("delete", "--raw=/api/v1/namespaces/" + namespace, "-f", "-",
         body={"apiVersion": "v1", "kind": "DeleteOptions",
               "preconditions": {"uid": uid, "resourceVersion": current["resourceVersion"]}})
    kube("wait", "--for=delete", "namespace/" + namespace, "--timeout=90s", timeout=100)


def run(kube, mode, primary, worker, registry, gotenberg):
    token = secrets.token_hex(10)
    namespace = "kubedev-worker-test-" + token
    labels = {"kubedev.io/worker-test": token}

    def create(kind, name, spec=None):
        metadata = {"name": name, "labels": {**labels, "app": name}}
        obj = {"apiVersion": "v1", "kind": kind, "metadata": metadata}
        if spec is not None:
            metadata["namespace"] = namespace
            obj["spec"] = spec
        return json.loads(kube("create", "-f", "-", "-o", "json", body=obj))

    stage = "node and image preflight"
    uid = None
    try:
        if mode not in ("--check", "--run") or primary == worker:
            raise ValueError
        for node in (primary, worker):
            if kube("get", "node/" + node, "-o", r"jsonpath={.metadata.labels.kubernetes\.io/hostname}") != node:
                raise ValueError
        if not re.fullmatch(r"gotenberg/gotenberg:[0-9.]+-chromium", gotenberg):
            raise ValueError
        image = tracker_image(kube, registry)
        if mode == "--check":
            return "Images and node selectors verified. No pods created."

        stage = "creating " + namespace
        uid = create("Namespace", namespace)["metadata"]["uid"]
        kube("wait", "--for=create", "serviceaccount/default", "-n", namespace, "--timeout=30s", timeout=40)
        stage = "worker registry pull"
        probe = create("Pod", "pull", pod(worker, image, ["exit(0);"], "Always"))
        wait_pod(kube, namespace, "pull", probe["metadata"]["uid"], worker)
        stage = "worker Gotenberg readiness"
        service = create("Service", "renderer", {"type": "ClusterIP", "selector": {**labels, "app": "renderer"},
                                                  "ports": [{"port": 3000, "targetPort": 3000}]})
        address = str(ipaddress.IPv4Address(service["spec"]["clusterIP"]))
        server = create("Pod", "renderer", pod(worker, gotenberg))
        wait_pod(kube, namespace, "renderer", server["metadata"]["uid"], worker, server=True)
        stage = "primary DNS, health and PDF conversion"
        host = "renderer." + namespace + ".svc.cluster.local"
        client = create("Pod", "client", pod(primary, image, [CLIENT, host, address]))
        wait_pod(kube, namespace, "client", client["metadata"]["uid"], primary)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Worker test failed during " + stage + ".") from exc
    finally:
        if uid:
            try:
                cleanup(kube, namespace, uid, labels)
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError("Check cleanup and ownership of " + namespace + ".") from exc
    return "Worker pull, placement, DNS, health and PDF conversion passed. Test namespace removed."


def main(mode, context, *args):
    def kube(*command, body=None, timeout=20):
        argv = ["/snap/bin/microk8s", "kubectl", "--context=" + context, f"--request-timeout={timeout}s"]
        result = subprocess.run([*argv, *command], input=json.dumps(body) if body else None, text=True,
                                capture_output=True, check=True, timeout=timeout + 5)
        return result.stdout.strip()

    try:
        print(run(kube, mode, *args))
    except RuntimeError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
