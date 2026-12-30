#!/usr/bin/env python3
"""Exercise worker admission with a fake kubectl and temporary snap locks."""

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "ansible/files/worker_cluster.py"
spec = importlib.util.spec_from_file_location("worker_cluster", SOURCE)
cluster = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cluster)


class WorkerClusterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.locks = Path(tmp.name)
        (self.locks / "ha-cluster").touch()
        self.primary = ["main", "primary-uid", "{}", "192.0.2.1", "True", "boot-a", "", ""]
        self.labels = {"kubernetes.io/hostname": "second", "node.kubernetes.io/microk8s-worker": "microk8s-worker"}
        self.worker = ["second", "other-uid", json.dumps(self.labels), "192.0.2.2", "True", "boot-b", "", ""]
        self.workloads = ["default|mariadb|" + json.dumps({cluster.PRIMARY: "true"}) + "||"]
        self.jobs = ["default|php-daily|" + json.dumps({cluster.TRACKER: "true"}) + "||"]
        self.networks = ["10.0.0.0/16", "10.1.0.0/16"]
        self.nodes = [self.primary]
        self.calico = None

    def kubectl(self, args, **kwargs):
        self.assertEqual(args[:4], ["fake", "kubectl", "--context=expected", "--request-timeout=15s"])
        self.assertEqual(args[4], "get")
        self.assertIn(args[6], ["-A", "-n"])
        self.assertGreater(kwargs["timeout"], 0)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertTrue(args[-1].startswith("jsonpath="))
        self.assertEqual(args[-2], "-o")
        return {
            "servicecidrs.networking.k8s.io": self.networks[0],
            "ippools.crd.projectcalico.org": self.networks[1],
            "nodes": "\n".join("|".join(row) for row in self.nodes),
            "daemonset/calico-node": self.calico or " ".join([str(len(self.nodes))] * 3),
            "deployments,statefulsets": "\n".join(self.workloads),
            "cronjobs.batch": "\n".join(self.jobs),
        }[args[5]]

    def check(self, name="second", ip="192.0.2.2"):
        with patch.object(cluster, "LOCKS", self.locks), patch.object(subprocess, "check_output", self.kubectl):
            return cluster.check("expected", "main", "192.0.2.1", name, ip, "fake")

    def test_primary_only_fresh_join_then_repeat(self):
        fresh = {"member": False, "boot_id": "", "primary_uid": "primary-uid", "networks": self.networks}
        self.assertEqual(self.check("-", "-"), fresh)
        self.assertEqual(self.check(), fresh)
        self.nodes.append(self.worker)
        self.assertEqual(self.check(), fresh | {"member": True, "boot_id": "boot-b"})
        self.jobs.clear()
        self.workloads.clear()
        self.assertTrue(self.check()["member"])

    def test_worker_conflicts_and_wrong_role(self):
        self.nodes.append(self.worker)
        for field, value in [(0, "other"), (3, "192.0.2.1"), (3, "192.0.2.9"), (4, "False"),
                             (5, ""), (6, "deleting"), (7, "true"), (2, "{}"),
                             (2, json.dumps(self.labels | {"node-role.kubernetes.io/control-plane": ""})),
                             (2, json.dumps(self.labels | {cluster.PRIMARY: "true"}))]:
            with self.subTest(field=field, value=value), self.assertRaises(SystemExit):
                self.nodes[1] = self.worker.copy()
                self.nodes[1][field] = value
                self.check()

    def test_control_plane_and_network(self):
        for lock in ["clustered.lock", "join-in-progress"]:
            (self.locks / lock).touch()
            with self.assertRaises(SystemExit):
                self.check()
            (self.locks / lock).unlink()
        for address in ("10.0.0.8", "10.1.0.8"):
            with self.assertRaises(SystemExit):
                self.check(ip=address)
        self.calico = "1 0 1"
        with self.assertRaises(SystemExit):
            self.check()
        self.calico = None
        self.networks[1] = "10.0.1.0/24"
        with self.assertRaises(SystemExit):
            self.check()

    def test_staged_worker_jobs(self):
        affinity = json.dumps(cluster.JOB_AFFINITY)
        name = "php-monitoring-push-monitors"
        for job in ("php-monitoring-push-monitors", "php-harvest-download", "php-download-all-data",
                    "php-download-dividends"):
            self.jobs.append(f"default|{job}|" + json.dumps({cluster.TRACKER: "true"}) + "||")
            self.check()
            self.jobs[-1] = f"default|{job}|||{affinity}"
            self.check()
        for row in [f"default|php-daily|||{affinity}", f"default|{name}||second|{affinity}",
                    f"default|{name}|||{affinity.replace('jobs', 'untested')}", f"default|{name}|||",
                    f"default|php-download-all-data|||{affinity.replace('true', 'jobs')}",
                    f"default|php-download-dividends|||{affinity.replace('true', 'jobs')}",
                    f"default|php-download-valuation-data|||{affinity}",
                    f"default|php-job-request-consumer|||{affinity}"]:
            self.jobs = [row]
            with self.subTest(row=row), self.assertRaises(SystemExit):
                self.check()

    def test_missing_selector_and_scheduler_bypass(self):
        for row in ["default|php-daily|||", "default|php-daily|{}|main|", "default|php-worker|||"]:
            self.jobs = [row]
            with self.assertRaises(SystemExit):
                self.check()
        self.jobs.clear()
        self.workloads.append("rabbitmq-app|rabbitmq|||")
        with self.assertRaises(SystemExit):
            self.check()


if __name__ == "__main__":
    unittest.main()
