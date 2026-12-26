#!/usr/bin/env python3
"""Exercise the NFS safety checks and smoke manifest offline with Mike Farah's yq v4."""

import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
check_paths = runpy.run_path(str(ROOT / "ansible/roles/nfs_server/files/inspect_server.py"))["check_paths"]


class ServerPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.share = self.root / "srv/kubedev-nfs"
        self.config = self.root / "etc/nfs.conf.d/kubedev.conf"
        self.export = self.root / "etc/exports.d/kubedev.exports"
        for path in (self.share, self.config, self.export):
            path.parent.mkdir(parents=True)

    def check(self, active=False):
        check_paths(self.root, "managed config", "managed export", active)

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
        for path in (self.config, self.export, self.share):
            with self.subTest(path=path.name):
                path.symlink_to(self.root / "absent")
                with self.assertRaises(ValueError):
                    self.check()
                path.unlink()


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
