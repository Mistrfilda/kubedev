#!/usr/bin/env python3
"""Check registry maintenance with fake Kubernetes and HTTP commands."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/cleanup-registry-images.sh"
MOCK = r'''
import json
from pathlib import Path
import subprocess
import sys

root = Path(sys.argv[0]).parent
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with (root / "calls.jsonl").open("a") as log:
    log.write(json.dumps([name, *args]) + "\n")
if name == "curl":
    if "--output" in args and "/tags/list" in args[-1]:
        target = args[args.index("--output") + 1]
        tags = ["1", "2", "3", "4", "5", "6"] if (root / "old-tags").exists() else []
        Path(target).write_text(json.dumps({"tags": tags}))
    if "--head" in args:
        print("Docker-Content-Digest: sha256:" + args[-1].split("/")[-1] * 64)
    if "DELETE" in args:
        print("202")
    if "POST" in args:
        print("202" if (root / "writes-allowed").exists() else "405")
    sys.exit(0)
if name == "sleep":
    sys.exit(0)
if args[:2] == ["get", "--raw=/readyz"]:
    sys.exit(0)
assert args[:2] == ["-n", "container-registry"] or args[0] == "get", args
if args[0] == "get":
    sys.exit(0)
args = args[2:]
if args[:3] == ["get", "deployment", "registry"]:
    if "go-template=" in args[-1]:
        print("app=registry,")
    elif (root / "maintenance.json").exists():
        if "{.name}" in args[-1]:
            print("REGISTRY_STORAGE_MAINTENANCE")
        else:
            print((root / "maintenance.json").read_text())
elif args[:2] == ["get", "pods"]:
    print("old-registry\t2026-10-27T19:30:00Z\ttrue")
    print("new-registry\t\ttrue")
    if (root / "multiple-ready").exists() and (root / "rolled-out").exists():
        print("another-registry\t\ttrue")
elif args[:2] == ["exec", "new-registry"]:
    if args[3:5] == ["sh", "-ec"]:
        # Exercise the actual in-pod probe against the fixture filesystem.
        paths = [str(root / path.lstrip("/")) for path in args[7:]]
        result = subprocess.run(["/bin/sh", *args[4:7], *paths], capture_output=True, text=True)
        print(result.stdout.replace(str(root), ""), end="")
        sys.exit(result.returncode)
    elif "garbage-collect" in args:
        if (root / "gc-failure").exists():
            print("unfiltered garbage collector diagnostic", file=sys.stderr)
            sys.exit(42)
        print("10 blobs marked, 2 blobs and 0 manifests eligible for deletion")
    elif "--version" in args:
        if (root / "probe-delayed").exists() and not (root / "probe-started").exists():
            (root / "probe-started").touch()
            print('container not found ("registry")', file=sys.stderr)
            sys.exit(1)
        print("registry version fixture")
    else:
        print("2G /var/lib/registry")
elif args[:2] == ["set", "env"] or args[:2] == ["rollout", "status"]:
    if args[:2] == ["rollout", "status"]:
        (root / "rolled-out").touch()
        if (root / "switch-version").exists():
            (root / "etc/distribution/config.yml").write_text("version: 0.1")
            (root / "etc/docker/registry/config.yml").unlink(missing_ok=True)
else:
    raise AssertionError(args)
'''


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.v2 = self.root / "etc/docker/registry/config.yml"
        self.v3 = self.root / "etc/distribution/config.yml"
        self.v2.parent.mkdir(parents=True)
        self.v3.parent.mkdir(parents=True)
        self.v2.write_text("version: 0.1")
        for command in ("kubectl", "curl", "sleep"):
            path = self.root / command
            path.write_text(f"#!{sys.executable}\n" + MOCK)
            path.chmod(0o755)

    def run_cleanup(self):
        self.result = subprocess.run(
            ["/bin/bash", str(SCRIPT), "--apply", "--garbage-collect"],
            env={"PATH": f"{self.root}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
                 "TMPDIR": str(self.root)},
            capture_output=True, text=True,
        )
        return [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]

    def assert_write_mode_restored(self, calls):
        changes = [call for call in calls if call[1:5] == ["-n", "container-registry", "set", "env"]]
        self.assertEqual(2, len(changes))
        self.assertIn('REGISTRY_STORAGE_MAINTENANCE={"readonly":{"enabled":true}}', changes[0])
        self.assertIn("REGISTRY_STORAGE_MAINTENANCE-", changes[1])

    def test_gc_uses_ready_non_terminating_pod_and_restores_writes(self):
        calls = self.run_cleanup()
        self.assertEqual(0, self.result.returncode, self.result.stderr)
        executions = [call for call in calls if "exec" in call]
        self.assertTrue(executions)
        self.assertTrue(all(call[4] == "new-registry" for call in executions))
        self.assertEqual(["/etc/docker/registry/config.yml"],
                         [call[-1] for call in calls if "garbage-collect" in call])
        self.assert_write_mode_restored(calls)

    def test_v3_uses_distribution_config_and_deletes_only_old_manifests(self):
        self.v2.rename(self.v3)
        (self.root / "old-tags").touch()
        calls = self.run_cleanup()
        self.assertEqual(0, self.result.returncode, self.result.stderr)
        self.assertEqual(["/etc/distribution/config.yml"],
                         [call[-1] for call in calls if "garbage-collect" in call])
        deleted = [call[-1] for call in calls if "DELETE" in call]
        self.assertEqual(2, len(deleted))
        self.assertTrue(all(url.endswith("/manifests/sha256:" + "1" * 64) for url in deleted))
        self.assert_write_mode_restored(calls)

    def test_no_deletion_with_missing_empty_or_ambiguous_config(self):
        (self.root / "old-tags").touch()
        self.v2.unlink()
        for state in ("missing", "empty", "ambiguous"):
            with self.subTest(state=state):
                if state == "empty":
                    self.v3.touch()
                if state == "ambiguous":
                    self.v2.write_text("version: 0.1")
                    self.v3.write_text("version: 0.1")
                calls = self.run_cleanup()
                self.assertNotEqual(0, self.result.returncode)
                self.assertFalse(any("DELETE" in call or "garbage-collect" in call
                                     or "env" in call for call in calls))

    def test_config_change_during_rollout_aborts_gc_and_restores_writes(self):
        (self.root / "switch-version").touch()
        calls = self.run_cleanup()
        self.assertNotEqual(0, self.result.returncode)
        self.assertFalse(any("garbage-collect" in call for call in calls))
        self.assert_write_mode_restored(calls)

    def test_failure_preserves_diagnostic_and_restores_writes(self):
        (self.root / "gc-failure").touch()
        calls = self.run_cleanup()
        self.assertNotEqual(0, self.result.returncode)
        self.assertIn("unfiltered garbage collector diagnostic", self.result.stderr)
        self.assert_write_mode_restored(calls)

    def test_ambiguous_ready_pods_abort_gc_and_restore_writes(self):
        (self.root / "multiple-ready").touch()
        calls = self.run_cleanup()
        self.assertNotEqual(0, self.result.returncode)
        self.assertFalse(any("garbage-collect" in call for call in calls))
        self.assert_write_mode_restored(calls)

    def test_waits_for_exec_connection_after_pod_becomes_ready(self):
        (self.root / "probe-delayed").touch()
        calls = self.run_cleanup()
        self.assertEqual(0, self.result.returncode, self.result.stderr)
        probes = [call for call in calls if "--version" in call]
        self.assertEqual(4, len(probes))
        self.assert_write_mode_restored(calls)

    def test_refuses_gc_if_registry_still_allows_uploads(self):
        (self.root / "writes-allowed").touch()
        calls = self.run_cleanup()
        self.assertNotEqual(0, self.result.returncode)
        self.assertIn("did not reject an upload", self.result.stderr)
        self.assertFalse(any("garbage-collect" in call for call in calls))
        self.assert_write_mode_restored(calls)

    def test_preserves_and_restores_existing_maintenance_settings(self):
        original = {"uploadpurging": {"enabled": False}, "readonly": {"enabled": False}}
        (self.root / "maintenance.json").write_text(json.dumps(original))
        calls = self.run_cleanup()
        self.assertEqual(0, self.result.returncode, self.result.stderr)
        changes = [call[-1] for call in calls if call[1:5] == ["-n", "container-registry", "set", "env"]]
        self.assertEqual(2, len(changes))
        applied = json.loads(changes[0].split("=", 1)[1])
        self.assertEqual({"enabled": False}, applied["uploadpurging"])
        self.assertEqual({"enabled": True}, applied["readonly"])
        self.assertEqual(original, json.loads(changes[1].split("=", 1)[1]))

    def test_existing_read_only_mode_is_left_intact(self):
        (self.root / "maintenance.json").write_text('{"readonly":{"enabled":true}}')
        calls = self.run_cleanup()
        self.assertEqual(0, self.result.returncode, self.result.stderr)
        self.assertFalse(any(call[1:5] == ["-n", "container-registry", "set", "env"] for call in calls))


if __name__ == "__main__":
    unittest.main()
