#!/usr/bin/env python3
"""Exercise worker-test.yml with local fixtures, without SSH or Kubernetes."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = runpy.run_path(str(ROOT / "ansible/files/worker_test.py"))
REGISTRY = "node-a.example.invalid:32000"
IMAGE = REGISTRY + "/my-portfolio-tracker-php:1.234"
GOTENBERG = "gotenberg/gotenberg:8.34.0-chromium"


class Smoke(unittest.TestCase):
    def setUp(self):
        self.objects = {}
        self.deleted = False
        self.image = IMAGE
        self.ready_image = IMAGE + " True"
        self.failure = None

    def kube(self, action, resource, *flags, body=None, timeout=None):
        if resource.startswith("node/"):
            return resource.split("/")[1]
        if resource == "deployment/php-deployment":
            return self.image
        if resource == "pods":
            return self.ready_image
        if action == "wait" and resource == "--for=create":
            self.assertEqual(flags[:3], ("serviceaccount/default", "-n", self.namespace))
            return ""
        if action == "create":
            meta = body["metadata"]
            name = meta["name"]
            if body["kind"] == "Namespace":
                if self.failure == "collision":
                    raise subprocess.CalledProcessError(1, ["create"])
                self.namespace = name
            else:
                self.assertEqual(self.namespace, meta["namespace"])
            meta.update(uid=name + "-uid", resourceVersion="17")
            if body["kind"] == "Service":
                body["spec"]["clusterIP"] = "192.0.2.7"
            self.objects[body["kind"], name] = body
            return json.dumps(body)
        if resource.startswith("pod/"):
            name = resource.split("/")[1]
            node = "node-a" if name == "client" else "node-b"
            if self.failure == "wrong node":
                node = "node-a"
            phase = "Running/True" if name == "renderer" else "Succeeded/False"
            if self.failure == name:
                phase = "Failed/False"
            return f"{name}-uid/{node}/{phase}"
        if action == "get" and resource.startswith("namespace/"):
            ns = self.objects["Namespace", self.namespace]
            if self.failure == "replaced":
                ns["metadata"]["uid"] = "foreign"
            return json.dumps(ns)
        if resource.startswith("pods,services,"):
            return "pod/foreign" if self.failure == "foreign" else ""
        if action == "delete":
            self.assertEqual(resource, "--raw=/api/v1/namespaces/" + self.namespace)
            self.assertEqual(flags, ("-f", "-"))
            self.assertEqual(body["preconditions"], {"uid": self.namespace + "-uid", "resourceVersion": "17"})
            self.deleted = True
            return ""
        self.assertEqual((action, resource, flags[0]), ("wait", "--for=delete", "namespace/" + self.namespace))

    def smoke(self, mode="--run"):
        return SCRIPT["run"](self.kube, mode, "node-a", "node-b", REGISTRY, GOTENBERG)

    def test_preview_and_rejected_images_do_not_create(self):
        self.smoke("--check")
        for self.image in (IMAGE + "/extra", IMAGE.replace(":32000/", ":32000.evil/"),
                           IMAGE.replace("-php:", "-php-other:"), IMAGE + "0"):
            with self.assertRaisesRegex(RuntimeError, "preflight"):
                self.smoke()
        self.image = IMAGE
        self.ready_image = IMAGE + " False"
        with self.assertRaisesRegex(RuntimeError, "preflight"):
            self.smoke()
        self.assertFalse(self.objects)

    def test_isolation_placement_and_cleanup(self):
        self.smoke()
        self.assertTrue(self.deleted)
        for name in ("pull", "renderer", "client"):
            spec = self.objects["Pod", name]["spec"]
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertEqual(spec["nodeSelector"], {"kubernetes.io/hostname": "node-a" if name == "client" else "node-b"})
            container, = spec["containers"]
            self.assertNotIn("env", container)
            self.assertNotIn("envFrom", container)
            if name == "renderer":
                self.assertEqual(container["image"], GOTENBERG)
                service = self.objects["Service", name]["spec"]
                self.assertEqual(service["type"], "ClusterIP")
                self.assertEqual(service["selector"], self.objects["Pod", name]["metadata"]["labels"])
                self.assertEqual(spec["volumes"], [{"name": "tmp", "emptyDir": {}}])
                continue
            self.assertNotIn("volumes", spec)
            self.assertEqual(container["image"], IMAGE)
            self.assertEqual(container["command"], ["php", "-n", "-r"])
            if name == "pull":
                self.assertEqual(container["imagePullPolicy"], "Always")
                self.assertEqual(container["args"], ["exit(0);"])
            else:
                self.assertEqual(container["args"], [SCRIPT["CLIENT"], "renderer." + self.namespace + ".svc.cluster.local", "192.0.2.7"])

    def test_failures_clean_up_only_our_namespace(self):
        for self.failure in ("pull", "renderer", "client", "wrong node", "collision", "replaced", "foreign"):
            with self.subTest(self.failure):
                self.deleted = False
                with self.assertRaises(RuntimeError):
                    self.smoke()
                self.assertEqual(self.deleted, self.failure not in ("collision", "replaced", "foreign"))

    def test_timeout_cleans_up(self):
        with patch("time.monotonic", side_effect=[0, 181]), self.assertRaises(RuntimeError):
            self.smoke()
        self.assertTrue(self.deleted)

    @unittest.skipUnless(shutil.which("php"), "Optional PHP CLI client check")
    def test_dns_health_and_render_request_without_network(self):
        stubs = r'''
        namespace Fixture;
        function gethostbyname($host) { return $host === "renderer" ? "192.0.2.7" : ""; }
        function sleep($time) {}
        function file_get_contents($url, $unused, $ctx) {
            if ($url === "http://renderer:3000/health") return '{"status":"up"}';
            $options = stream_context_get_options($ctx)["http"];
            if ($url !== "http://renderer:3000/forms/chromium/convert/html" ||
                $options["method"] !== "POST" ||
                !str_contains($options["content"], 'name="files"; filename="index.html"')) exit(3);
            return $GLOBALS["argv"][3];
        }
        '''
        for host, result, code in (("bad", "%PDF-", 1), ("renderer", "html", 2), ("renderer", "%PDF-1.4", 0)):
            cmd = ["php", "-n", "-r", stubs + SCRIPT["CLIENT"], host, "192.0.2.7", result]
            self.assertEqual(subprocess.run(cmd).returncode, code)


class Playbook(unittest.TestCase):
    def test_selection_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ansible/files").mkdir(parents=True)
            (root / "deployment").mkdir()
            for path in ("ansible/worker-test.yml", "deployment/gotenberg-deployment.yaml"):
                shutil.copyfile(ROOT / path, root / path)
            (root / "ansible/worker-verify.yml").write_text(
                "- hosts: localhost\n  gather_facts: false\n  tasks:\n    - set_fact: {pi_worker_verified: true}\n")
            (root / "ansible/files/worker_test.py").write_text(
                "import sys\nprint('simulated', sys.argv[1])\n")
            (root / "hosts").write_text(
                "[primary]\npi_a k8s_node_name=node-a\n[workers]\npi_b k8s_node_name=node-b\n"
                f"[all:vars]\nansible_connection=local\nansible_python_interpreter={sys.executable}\n"
                f"pi_registry={REGISTRY}\nk8s_context=test\n")
            for flags, result in ((["--check"], "--check"), ([], None), (["-e", "pi_test_worker=pi_a"], None),
                                  (["-e", "pi_test_worker=pi_b"], "--run"),
                                  (["-e", "pi_test_worker=pi_b", "--check"], "--check"),
                                  (["-e", "pi_test_worker=pi_b", "--limit", "primary"], None)):
                cmd = ["ansible-playbook", "-i", "hosts", "ansible/worker-test.yml", "-e", "pi_worker=pi_b", *flags]
                proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, env={
                    "PATH": os.environ["PATH"], "HOME": tmp, "ANSIBLE_LOCAL_TEMP": tmp,
                    "ANSIBLE_SSH_EXECUTABLE": "/usr/bin/false",
                })
                self.assertEqual(proc.returncode, 0 if result else 2, proc.stdout + proc.stderr)
                if result:
                    self.assertIn("simulated " + result, proc.stdout)
                else:
                    self.assertIn("Set pi_test_worker", proc.stdout)


if __name__ == "__main__":
    unittest.main()
