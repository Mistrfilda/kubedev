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
        self.assertFalse(check_live(primary, client))
        self.assertTrue(check_live(oauth + primary, client))
        for text in (oauth, primary + oauth * 2, primary + oauth.replace(client, "*"),
                     primary + oauth.replace("(ro,", "(rw,"), primary + oauth.replace("root_", "no_root_")):
            with self.assertRaises(ValueError):
                check_live(text, client)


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
