#!/usr/bin/env python3
"""Verify workload placement and deployment entry points offline with Mike Farah's yq v4."""

import importlib.util
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PRIMARY = {"kubedev.io/primary": "true"}
TRACKER = {"kubedev.io/tracker-nfs": "true"}
GOTENBERG_AFFINITY = {
    "preferredDuringSchedulingIgnoredDuringExecution": [{
        "weight": 100,
        "preference": {"matchExpressions": [{
            "key": "node.kubernetes.io/microk8s-worker", "operator": "In", "values": ["microk8s-worker"],
        }]},
    }],
}
LOG = "my-pt-log-nfs"
BROWSER = "my-pt-puppeter-nfs"


def project(pattern, fields):
    # Keep environment values, images and commands out of test output.
    query = '''[select(.kind != null) | {
        "kind": .kind, "name": .metadata.name, "namespace": (.metadata.namespace // "default"),
    ''' + fields + '}]'
    return json.loads(subprocess.check_output(
        ["yq", "eval-all", "-o=json", query, *sorted(ROOT.glob(pattern))]
    ))


POD_FIELDS = '''
    "placement": (POD.nodeSelector // {}), "direct": (POD | has("nodeName")),
    "affinity": (POD.affinity.nodeAffinity // {}),
    "mounts": [POD.containers[]?.volumeMounts[]?.name],
    "volumes": [POD.volumes[]? | select(.persistentVolumeClaim != null) |
        {"name": .name, "claim": .persistentVolumeClaim.claimName}]
'''


class GuardChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("placement", ROOT / "scripts/check-placement.py")
        cls.guard = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            spec.loader.exec_module(cls.guard)
        finally:
            sys.path.pop(0)

    @staticmethod
    def node(name, **labels):
        return {"metadata": {"name": name, "labels": {"kubernetes.io/hostname": name, **labels}},
                "spec": {}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}}

    def test_node_identity_and_duplicate_roles(self):
        main = self.node("a")
        workers = [self.node("b")]
        self.guard.check_node([main] + workers, "a", True)
        with self.assertRaises(ValueError):
            self.guard.check_node([main] + workers, "a", False)
        main["metadata"]["labels"].update(PRIMARY | TRACKER)
        self.guard.check_node([main] + workers, "a", False)
        for labels in [PRIMARY, TRACKER, {"kubernetes.io/hostname": "a"}]:
            with self.assertRaises(ValueError):
                self.guard.check_node([main, self.node("b", **labels)], "a", True)
        main["spec"]["unschedulable"] = True
        with self.assertRaises(ValueError):
            self.guard.check_node([main], "a", False)

    def test_require_first_consumer_and_correct_provisioner(self):
        storage = {"provisioner": "microk8s.io/hostpath", "volumeBindingMode": "WaitForFirstConsumer",
                   "metadata": {"name": "microk8s-hostpath",
                                "annotations": {"storageclass.kubernetes.io/is-default-class": "true"}}}
        self.guard.check_class([storage, {"metadata": {"name": "nfs-shared"}}])
        other = {"metadata": {"name": "other",
                              "annotations": {"storageclass.beta.kubernetes.io/is-default-class": "true"}}}
        with self.assertRaises(ValueError):
            self.guard.check_class([storage, other])
        for change in ({"volumeBindingMode": "Immediate"}, {"provisioner": "other"},
                       {"metadata": {"annotations": {}}}):
            with self.assertRaises(ValueError):
                self.guard.check_class([storage | change])

    def test_primary_must_be_eligible_to_announce_a_separate_address(self):
        primary, worker = self.node("a"), self.node("b")
        for node, ip in [(primary, "192.0.2.1"), (worker, "192.0.2.2")]:
            node["status"]["addresses"] = [{"type": "InternalIP", "address": ip}]
        for address in ("192.0.2.1", "192.0.2.2"):
            with self.assertRaisesRegex(ValueError, "belongs to a node"):
                self.guard.check_node([primary, worker], "a", True, address)
        self.guard.check_node([primary, worker], "a", True, "192.0.2.3")
        primary["metadata"]["labels"]["node.kubernetes.io/exclude-from-external-load-balancers"] = ""
        with self.assertRaisesRegex(ValueError, "excluded"):
            self.guard.check_node([primary, worker], "a", True, "192.0.2.3")

    def test_tracker_worker_requires_current_nfs_verification(self):
        primary = self.node("a", **PRIMARY, **TRACKER)
        worker = self.node("b", **TRACKER, **{"node.kubernetes.io/microk8s-worker": "microk8s-worker"})
        worker["status"]["addresses"] = [{"type": "InternalIP", "address": "192.0.2.2"}]
        worker["metadata"]["uid"] = "current"
        for value in ("true", "jobs"):
            worker["metadata"]["labels"][self.guard.TRACKER] = value
            for marker in ("", "former:192.0.2.2", "current:192.0.2.4"):
                worker["metadata"]["annotations"] = {"kubedev.io/nfs-verified": marker}
                with self.subTest(value=value, marker=marker), self.assertRaisesRegex(ValueError, "NFS verification"):
                    self.guard.check_node([primary, worker], "a", False)
            worker["metadata"]["annotations"]["kubedev.io/nfs-verified"] = "current:192.0.2.2"
            self.guard.check_node([primary, worker], "a", False)
        for label in ("node.kubernetes.io/microk8s-controlplane", "node-role.kubernetes.io/control-plane",
                      "node-role.kubernetes.io/master"):
            worker["metadata"]["labels"][label] = ""
            with self.assertRaisesRegex(ValueError, "NFS verification"):
                self.guard.check_node([primary, worker], "a", False)
            del worker["metadata"]["labels"][label]
        del worker["metadata"]["labels"]["node.kubernetes.io/microk8s-worker"]
        with self.assertRaisesRegex(ValueError, "NFS verification"):
            self.guard.check_node([primary, worker], "a", False)

    def test_missing_and_pending_claims_only_for_new_installs(self):
        pending = {"status": {"phase": "Pending"}, "metadata": {},
                   "spec": {"storageClassName": "microk8s-hostpath"}}
        def read(resource, *args, **kwargs):
            return pending if resource.startswith("pvc/") else existing

        existing = None
        self.guard.check_claim(read, "uptime-kuma", "a")
        with self.assertRaises(ValueError):
            self.guard.check_claim(read, "registry", "a")
        existing = "statefulset.apps/uptime-kuma"
        with self.assertRaises(ValueError):
            self.guard.check_claim(read, "uptime-kuma", "a")
        pending = None
        with self.assertRaises(ValueError):
            self.guard.check_claim(read, "uptime-kuma", "a")
        existing = None
        self.guard.check_claim(read, "uptime-kuma", "a")


class Placement(unittest.TestCase):
    def check_pod(self, pod, selector, claims, affinity=None):
        self.assertFalse(pod["direct"], "nodeName bypasses the scheduler")
        self.assertEqual(pod["affinity"], affinity or {})
        self.assertEqual(pod["placement"], selector)
        self.assertCountEqual([v["claim"] for v in pod["volumes"]], claims)
        for volume in pod["volumes"]:
            self.assertIn(volume["name"], pod["mounts"])

    def test_workloads_and_services(self):
        workloads = project("deployment/*.yaml", '''
            "selector": .spec.selector.matchLabels, "labels": .spec.template.metadata.labels,
            "templates": [.spec.volumeClaimTemplates[]? |
                {"name": .metadata.name, "explicitClass": (.spec | has("storageClassName")),
                 "storage": .spec.resources.requests.storage, "modes": .spec.accessModes}],
        ''' + POD_FIELDS.replace("POD", ".spec.template.spec"))
        services = project("services/*-service.yaml", '"selector": .spec.selector')
        expected = {
            "mariadb": ("default", PRIMARY, ["mariadb-pvc"]),
            "rabbitmq": ("rabbitmq-app", PRIMARY, []),
            "uptime-kuma": ("uptime-kuma", PRIMARY, ["uptime-kuma-pvc"]),
            "valkey": ("valkey", PRIMARY, []),
            "php-deployment": ("default", TRACKER, [LOG, BROWSER, "my-pt-oauth-nfs"]),
            "nginx-deployment": ("default", TRACKER, ["my-pt-nginx-log-nfs"]),
            "morris-app-log-viewer": ("default", TRACKER, [LOG]),
            "gotenberg": ("gotenberg", {}, []),
        }
        self.assertCountEqual([w["name"] for w in workloads], list(expected))
        for workload in workloads:
            name = workload["name"]
            with self.subTest(name=name):
                ns, selector, claims = expected[name]
                self.assertEqual(workload["namespace"], ns)
                self.check_pod(workload, selector, claims, GOTENBERG_AFFINITY if name == "gotenberg" else None)
                self.assertTrue(workload["selector"].items() <= workload["labels"].items())
                matches = [s for s in services if s["namespace"] == ns and s["selector"]
                           and s["selector"].items() <= workload["labels"].items()]
                self.assertEqual(len(matches), 1)
                if name == "rabbitmq":
                    self.assertEqual(workload["kind"], "StatefulSet")
                    self.assertEqual(workload["templates"], [{
                        "name": "rabbitmq-data", "explicitClass": False, "storage": "2Gi", "modes": ["ReadWriteOnce"],
                    }])
                    self.assertIn("rabbitmq-data", workload["mounts"])
                else:
                    self.assertEqual(workload["templates"], [])

    def test_cronjobs_and_consumers(self):
        jobs = project("cronjobs/*.yaml", POD_FIELDS.replace("POD", ".spec.jobTemplate.spec.template.spec"))
        names = {job["name"] for job in jobs}
        self.assertEqual(len(jobs), 17)
        self.assertEqual(len(names), 17)
        log_only = {"php-work-report-generate", "php-redis-cache-gc"}
        admission = runpy.run_path(str(ROOT / "ansible/files/worker_cluster.py"))
        eligible = {
            "php-monitoring-push-monitors", "php-harvest-download", "php-download-all-data", "php-download-dividends",
        }
        self.assertEqual(admission["WORKER_JOBS"], eligible)
        self.assertTrue(eligible <= names)
        self.assertTrue(log_only | {"php-job-request-consumer", "php-notification-queue-consumer"} <= names)
        for job in jobs:
            with self.subTest(job=job["name"]):
                self.assertEqual((job["kind"], job["namespace"]), ("CronJob", "default"))
                if job["name"] in eligible:
                    self.check_pod(job, {}, [LOG, BROWSER], admission["JOB_AFFINITY"])
                else:
                    self.check_pod(job, TRACKER, [LOG] if job["name"] in log_only else [LOG, BROWSER])

    def test_fresh_local_claims_are_dynamic(self):
        for app, ns in [("mariadb", "default"), ("uptime-kuma", "uptime-kuma")]:
            with self.subTest(app=app):
                claim, = project(f"volumes/{app}-pvc.yaml", '''
                    "class": .spec.storageClassName, "selector": (.spec | has("selector")),
                    "prebound": (.spec | has("volumeName"))
                ''')
                self.assertEqual(claim, {
                    "kind": "PersistentVolumeClaim", "name": app + "-pvc", "namespace": ns,
                    "class": "microk8s-hostpath", "selector": False, "prebound": False,
                })


class DeployGuard(unittest.TestCase):
    def run_deploy(self, script, *, reject=False, claim="bound"):
        # A temporary checkout and isolated PATH keep these tests away from the real cluster.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            for cmd in ("date", "dirname"):
                (root / cmd).symlink_to(shutil.which(cmd))
            (root / "python3").symlink_to(sys.executable)
            (scripts / "check-placement.py").write_text(
                'import sys\nfrom pathlib import Path\nPath("guard").write_text(sys.argv[1])\n'
                f'sys.exit({42 if reject else 0})\n'
            )
            (root / "microk8s").write_text('''#!/bin/sh
echo "$*" >> calls
case "$*" in
    *"get pvc/uptime-kuma-pvc"*)
        case "$CLAIM" in
            bound) echo persistentvolumeclaim/uptime-kuma-pvc ;;
            error) exit 43 ;;
        esac ;;
esac
''')
            (root / "microk8s").chmod(0o755)
            filename = f"deploy-{script}.sh"
            source = (ROOT / "scripts" / filename).read_text()
            (scripts / filename).write_text(source.replace("/snap/bin/microk8s", "microk8s"))
            log = root / "calls"
            log.touch()
            result = subprocess.run(["/bin/bash", scripts / filename], cwd=root,
                                    env={"PATH": str(root), "CLAIM": claim}, capture_output=True, timeout=5)
            return result.returncode, (root / "guard").read_text(), log.read_text().splitlines()

    def test_refused_placement_stops_before_kubectl(self):
        for script, target in [("rabbitmq", "rabbitmq"), ("uptime-kuma", "uptime-kuma"), ("valkey", "valkey"),
                               ("morris", "morris"), ("my-portfolio-tracker", "tracker")]:
            with self.subTest(script=script):
                self.assertEqual(self.run_deploy(script, reject=True), (42, target, []))

    def test_kuma_only_creates_a_missing_claim(self):
        for state in ("bound", "missing", "error"):
            with self.subTest(state=state):
                code, _, calls = self.run_deploy("uptime-kuma", claim=state)
                self.assertEqual(code, 43 if state == "error" else 0)
                volumes = [call for call in calls if "/volumes/" in call]
                self.assertEqual(len(volumes), int(state == "missing"))
                if volumes:
                    self.assertIn(" create -f ", volumes[0])
                    self.assertTrue(volumes[0].endswith("/volumes/uptime-kuma-pvc.yaml"))
                self.assertEqual(any("/deployment/" in call for call in calls), state != "error")


if __name__ == "__main__":
    unittest.main()
