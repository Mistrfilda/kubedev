#!/usr/bin/env python3
"""Exercise the NFS safety checks and smoke manifest offline with Mike Farah's yq v4."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
inspection = runpy.run_path(str(ROOT / "ansible/roles/nfs_server/files/inspect_server.py"))
check_paths = inspection["check_paths"]
check_live = inspection["check_live"]
membership = runpy.run_path(str(ROOT / "ansible/files/worker_nfs_clients.py"))
probe = runpy.run_path(str(ROOT / "ansible/files/worker_nfs_probe.py"))


class ServerPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.share = self.root / "srv/kubedev-nfs"
        self.config = self.root / "etc/nfs.conf.d/kubedev.conf"
        self.export = self.root / "etc/exports.d/kubedev.exports"
        self.oauth = self.root / "srv/kubedev-oauth"
        self.oauth_export = self.root / "etc/exports.d/kubedev-oauth.exports"
        for path in (self.share, self.config, self.export):
            path.parent.mkdir(parents=True)

    def check(self, active=False):
        return check_paths(self.root, "managed config", "managed export", active, "managed OAuth export")

    def test_fresh_partial_and_managed(self):
        self.check()
        self.config.write_text("managed config")
        self.check()
        self.export.write_text("managed export")
        self.share.mkdir()
        (self.share / "existing-volume").mkdir()
        (self.root / "etc/exports").write_text("# examples only\n")
        self.check(active=True)
        self.check(active=True)

    def test_unmanaged_share_or_running_server(self):
        with self.assertRaises(ValueError):
            self.check(active=True)
        self.share.mkdir()
        (self.share / "existing-data").touch()
        with self.assertRaises(ValueError):
            self.check()

    def test_conflicts_and_symlinks(self):
        for path in (self.config, self.export, self.root / "etc/exports", self.export.parent / "other.exports"):
            with self.subTest(path=path.name):
                path.write_text("/other 192.0.2.1(ro)\n")
                with self.assertRaises(ValueError):
                    self.check()
                path.unlink()
        for path in (self.config, self.export, self.share, self.oauth, self.oauth_export):
            with self.subTest(path=path.name):
                path.symlink_to(self.root / "absent")
                with self.assertRaises(ValueError):
                    self.check()
                path.unlink()

    def test_oauth_upgrade_and_strict_ownership(self):
        self.config.write_text("managed config")
        self.export.write_text("managed export")
        self.share.mkdir()
        self.assertFalse(self.check(active=True))
        self.oauth.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            self.check(active=True)
        self.oauth_export.write_text("foreign")
        with self.assertRaises(ValueError):
            self.check(active=True)
        self.oauth_export.write_text("managed OAuth export")
        original_stat = Path.stat

        def as_php(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if path == self.oauth:
                # Simulate the PHP account without chown or privileges on the controller.
                return os.stat_result((*info[:4], 33, 33, *info[6:]))
            return info

        with patch.object(Path, "stat", as_php):
            self.assertTrue(self.check(active=True))
            self.oauth.chmod(0o770)
            with self.assertRaises(ValueError):
                self.check(active=True)

    def test_live_export_allowlist(self):
        client = "192.0.2.1"
        primary = f"/srv/kubedev-nfs {client}(rw,sync,no_subtree_check,root_squash)\n"
        oauth = f"/srv/kubedev-oauth {client}(ro,sync,no_subtree_check,root_squash)\n"
        self.assertFalse(check_live(primary, [client])["/srv/kubedev-oauth"])
        self.assertTrue(check_live(oauth + primary, [client])["/srv/kubedev-oauth"])
        for text in (oauth, primary + oauth * 2, primary + oauth.replace(client, "*"),
                     primary + oauth.replace("(ro,", "(rw,"), primary + oauth.replace("root_", "no_root_")):
            with self.assertRaises(ValueError):
                check_live(text, [client])

    def test_only_selected_ip_can_be_missing(self):
        ips = ["192.0.2.1", "192.0.2.2", "192.0.2.3"]
        options = "(rw,sync,no_subtree_check,root_squash)"
        wanted = "/srv/kubedev-nfs" + "".join(" " + ip + options for ip in ips)
        previous = wanted.replace(" " + ips[1] + options, "")
        self.config.write_text("managed config")
        self.share.mkdir()
        for value in (previous, wanted):
            self.export.write_text(value)
            check_paths(self.root, "managed config", wanted, True, "", ips[1])
        for value in (previous.replace(ips[2], "*"), wanted.replace(ips[1], "192.0.2.0/24"),
                      wanted.replace("root_squash", "no_root_squash"), wanted + " 192.0.2.4" + options):
            self.export.write_text(value)
            with self.assertRaises(ValueError):
                check_paths(self.root, "managed config", wanted, True, "", ips[1])

        def table(ip):
            return (f"/srv/kubedev-nfs {ip}{options}\n"
                    f"/srv/kubedev-oauth {ip}{options.replace('rw', 'ro')}\n")

        old = table(ips[0]) + table(ips[2])
        new = table(ips[1])
        for stage in ("", *new.splitlines(keepends=True), new):
            check_live(old + stage, ips, ips[1])
        check_live(old + new, ips)
        for value in (old, old + new + table("192.0.2.4"), old + new.replace("ro,", "rw,")):
            with self.assertRaises(ValueError):
                check_live(value, ips)
        with self.assertRaises(ValueError):
            check_live(table(ips[0]), ips, ips[1])


class Workers(unittest.TestCase):
    def setUp(self):
        self.ips = {"primary": "10.10.1.11", "first": "10.10.1.13", "second": "10.10.1.12"}
        self.nodes = []
        for name, ip in self.ips.items():
            labels = {"kubernetes.io/hostname": name}
            if name == "primary":
                labels["kubedev.io/primary"] = "true"
            else:
                labels["node.kubernetes.io/microk8s-worker"] = "microk8s-worker"
            proof = {membership["PROOF"]: "first:" + ip} if name == "first" else {}
            self.nodes.append({"metadata": {"name": name, "uid": name, "labels": labels, "annotations": proof},
                               "spec": {}, "status": {"addresses": [{"type": "InternalIP", "address": ip}],
                                                      "conditions": [{"type": "Ready", "status": "True"}]}})
        self.primary = self.ips.pop("primary")

    def clients(self, selected=""):
        return membership["clients"](self.nodes, "primary", self.primary, self.ips, selected)

    def test_membership_and_retries(self):
        self.assertEqual(self.clients()["clients"], [self.primary, self.ips["first"]])
        expected = [self.primary, self.ips["second"], self.ips["first"]]
        self.assertEqual(self.clients("second")["clients"], expected)
        self.assertFalse(self.clients("second")["verified"])
        self.nodes[2]["metadata"]["annotations"][membership["PROOF"]] = "second:" + self.ips["second"]
        self.assertTrue(self.clients("second")["verified"])
        self.assertEqual(self.clients()["clients"], expected)
        self.nodes = self.nodes[:1]
        self.assertEqual(self.clients()["clients"], [self.primary])
        with self.assertRaises(ValueError):
            self.clients("second")

    def test_scoped_placement_needs_current_proof(self):
        self.assertIsNone(self.clients("first")["tracker"])
        for value in ("jobs", "true"):
            with patch.dict(self.nodes[1]["metadata"]["labels"], {membership["TRACKER"]: value}):
                self.assertEqual(self.clients("first")["tracker"], value)
                self.assertEqual(self.clients()["clients"], [self.primary, self.ips["first"]])
                with patch.dict(self.nodes[1]["metadata"], {"uid": "replacement"}), self.assertRaises(ValueError):
                    self.clients()

    def test_reject_stale_unknown_or_ineligible_nodes(self):
        for obj, change in (
                (self.nodes[1]["metadata"], {"uid": "replacement"}),
                (self.nodes[2]["metadata"]["labels"], {membership["TRACKER"]: "true"}),
                (self.nodes[2]["metadata"]["labels"], {membership["TRACKER"]: "jobs"}),
                (self.nodes[1]["metadata"]["labels"], {membership["TRACKER"]: "unknown"}),
                (self.nodes[2]["metadata"]["labels"], {"node-role.kubernetes.io/master": ""}),
                (self.nodes[2]["spec"], {"unschedulable": True}),
                (self.nodes[2]["status"]["conditions"][0], {"status": "False"}),
                (self.ips, {"second": self.primary}), (self.ips, {"first": "10.10.1.42"})):
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(ValueError):
                self.clients("second")
        del self.ips["first"]
        with self.assertRaises(ValueError):
            self.clients("second")


class WorkerProbe(unittest.TestCase):
    def test_isolation_and_permissions(self):
        pods = probe["pods"]("primary", "worker", "192.0.2.1", "test-image")
        for stage, node in (("start", "primary"), ("worker", "worker"), ("finish", "primary")):
            spec = pods[stage]
            self.assertEqual(spec["nodeSelector"], {"kubernetes.io/hostname": node})
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertEqual(spec["volumes"][0]["persistentVolumeClaim"], {"claimName": "roundtrip"})
            containers = spec["initContainers"] + spec["containers"]
            for container in containers:
                self.assertTrue(container["securityContext"]["runAsNonRoot"])
                subprocess.run(["/bin/sh", "-n", "-c", container["args"][0]], check=True)
            if stage == "worker":
                self.assertEqual([(c["securityContext"]["runAsUser"], c["securityContext"]["runAsGroup"])
                                  for c in containers], [(33, 33), (101, 101), (100, 100)])
                self.assertTrue(spec["volumes"][1]["nfs"]["readOnly"])
                self.assertTrue(containers[0]["volumeMounts"][1]["readOnly"])
                self.assertTrue(containers[-1]["volumeMounts"][0]["readOnly"])
                self.assertEqual([len(c["volumeMounts"]) for c in containers], [2, 1, 1])
            else:
                self.assertEqual(len(spec["volumes"]), 1)

    def test_isolated_round_trip_and_refusal_to_adopt_or_delete_foreign_objects(self):
        uid = "12345678-0000-0000-0000-123456789abc"
        name = "pvc-" + uid
        server = "192.0.2.1"

        def kube(action, resource, *args, body=None):
            if action == "create":
                meta = body["metadata"]
                meta.update(uid=uid, resourceVersion="4")
                if body["kind"] == "Namespace":
                    objects["namespace/" + meta["name"]] = body
                elif body["kind"] == "PersistentVolumeClaim":
                    self.assertEqual(body["spec"]["accessModes"], ["ReadWriteMany"])
                    body["status"] = {"phase": "Bound"}
                    body["spec"]["volumeName"] = name
                    objects["pvc/roundtrip"] = body
                else:
                    self.assertEqual(body["kind"], "Pod")
                    created.append(meta["name"])
                    body["status"] = {"phase": "Succeeded"}
                    body["spec"]["nodeName"] = body["spec"]["nodeSelector"]["kubernetes.io/hostname"]
                    if fault == "node":
                        body["spec"]["nodeName"] = "unexpected"
                    objects["pod/" + meta["name"]] = body
                return json.dumps(body)
            if action == "delete":
                self.assertEqual(body["preconditions"], {"uid": uid, "resourceVersion": "4"})
                deleted.append(resource.split("/")[3])
                return ""
            self.assertEqual(action, "get")
            if resource.startswith("pods,"):
                return "service/foreign" if fault == "foreign" else ""
            if resource == "pv/" + name:
                attrs = {"server": server, "share": probe["SHARE"], "subdir": name}
                if fault == "binding" or (deleted and fault == "released"):
                    attrs["subdir"] = "another-pvc"
                return json.dumps({
                    "metadata": {"name": name, "uid": uid, "resourceVersion": "4"},
                    "status": {"phase": "Released" if deleted else "Bound"},
                    "spec": {"persistentVolumeReclaimPolicy": "Retain", "storageClassName": "nfs-shared",
                             "claimRef": {"namespace": args[1], "name": "roundtrip", "uid": uid},
                             "csi": {"driver": "nfs.csi.k8s.io", "volumeAttributes": attrs}}})
            return json.dumps(objects[resource])

        for fault in ("", "binding", "node", "foreign", "released"):
            created, deleted, objects = [], [], {}
            arguments = (kube, "primary", "worker", server, "test-image")
            with self.subTest(fault=fault):
                if fault:
                    with self.assertRaises(RuntimeError):
                        probe["run"](*arguments)
                    self.assertEqual(deleted, ["namespaces"] if fault == "released" else [])
                    if fault == "binding":
                        self.assertFalse(created)
                else:
                    self.assertEqual(probe["run"](*arguments), name)
                    self.assertEqual(created, ["start", "worker", "finish"])
                    self.assertEqual(deleted, ["namespaces", "persistentvolumes"])


class SmokeManifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.namespace, cls.claim, cls.writer, cls.reader = json.loads(subprocess.check_output(
            ["yq", "eval-all", "-o=json", "[.]", ROOT / "storage/nfs-smoke.yaml"]
        ))

    def test_isolated_claim_and_mounts(self):
        self.assertEqual(self.namespace["kind"], "Namespace")
        self.assertEqual(self.namespace["metadata"]["name"], "kubedev-nfs-test")
        for obj in (self.claim, self.writer, self.reader):
            self.assertEqual(obj["metadata"]["namespace"], self.namespace["metadata"]["name"])
        self.assertEqual(self.claim["kind"], "PersistentVolumeClaim")
        self.assertEqual(self.claim["metadata"]["name"], "nfs-smoke")
        self.assertEqual(self.claim["spec"]["accessModes"], ["ReadWriteMany"])
        self.assertEqual(self.claim["spec"]["storageClassName"], "nfs-shared")
        for pod, role in ((self.writer, "writer"), (self.reader, "reader")):
            self.assertEqual(pod["kind"], "Pod")
            self.assertEqual(pod["metadata"]["name"], "nfs-" + role)
            spec = pod["spec"]
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertEqual(spec["restartPolicy"], "Never")
            self.assertGreater(spec["activeDeadlineSeconds"], 0)
            container, = spec["containers"]
            volume, = spec["volumes"]
            mount, = container["volumeMounts"]
            self.assertEqual(mount["name"], volume["name"])
            self.assertEqual(mount["mountPath"], "/shared")
            claim = volume["persistentVolumeClaim"]
            self.assertEqual(claim["claimName"], self.claim["metadata"]["name"])
            self.assertEqual(claim.get("readOnly", False), role == "reader")
            self.assertEqual(mount.get("readOnly", False), role == "reader")

    def test_writer_and_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            def execute(pod):
                container = pod["spec"]["containers"][0]
                script, = container["args"]
                # Use a fresh local directory and make the finite retry loop fast.
                script = "sleep() { :; }\n" + script.replace("/shared/", "./")
                return subprocess.run([*container["command"], script], cwd=tmp, capture_output=True, timeout=5).returncode

            self.assertNotEqual(execute(self.reader), 0)
            self.assertEqual(execute(self.writer), 0)
            self.assertEqual(execute(self.reader), 0)
            marker, = Path(tmp).iterdir()
            marker.write_text("stale\n")
            self.assertNotEqual(execute(self.writer), 0)
            self.assertEqual(marker.read_text(), "stale\n")
            self.assertNotEqual(execute(self.reader), 0)


if __name__ == "__main__":
    unittest.main()
