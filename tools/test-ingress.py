#!/usr/bin/env python3
"""Exercise the ingress trial planner without Kubernetes, DNS or LAN access."""

import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "ansible/files/ingress.py"
spec = importlib.util.spec_from_file_location("ingress", path)
ingress = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ingress)

CURRENT = "10.10.1.50"
CANDIDATE = "10.10.1.51"
HOST = "tracker.example.invalid"
POOLS = "ipaddresspools.metallb.io"
ADS = "l2advertisements.metallb.io"


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.original = {
            "metadata": {"name": "traefik", "namespace": "traefik", "uid": "original-uid"},
            "spec": {
                "type": "LoadBalancer", "externalTrafficPolicy": "Cluster",
                "selector": {"app.kubernetes.io/name": "traefik"},
                "ports": [{"name": name, "port": port, "protocol": "TCP", "targetPort": name, "nodePort": node}
                          for name, port, node in [("web", 80, 31080), ("websecure", 443, 31443)]],
            },
            "status": {"loadBalancer": {"ingress": [{"ip": CURRENT}]}},
        }
        backend = {"service": {"name": "nginx-service", "port": {"number": 80}}}
        self.route = {"path": "/", "pathType": "Prefix", "backend": backend}
        self.cluster = {
            "nodes": [{"metadata": {"name": "node-a", "labels": {"kubedev.io/primary": "true"}},
                       "status": {"addresses": [{"type": "InternalIP", "address": CURRENT}],
                                  "conditions": [{"type": "Ready", "status": "True"}]}}],
            "ingress/traefik-ingress": [{"spec": {"ingressClassName": "traefik", "rules": [
                {"host": HOST, "http": {"paths": [self.route]}}]}}],
            POOLS: [{"metadata": {"name": "default-addresspool", "namespace": "metallb-system", "uid": "pool"},
                     "spec": {"addresses": [f"{CURRENT}-{CURRENT}"], "autoAssign": True}}],
            ADS: [{"metadata": {"namespace": "metallb-system", "name": "default-advertise-all-pools", "uid": "ad"},
                   "spec": {}}],
            "services": [self.original],
        }
        self.neighbor = self.enterContext(patch.object(ingress, "check_neighbor"))
        self.enterContext(patch.object(ingress, "check_lan", return_value="eth0"))

    def plan(self, state="present", current=CURRENT):
        def get(resource, namespace=None):
            if resource.startswith("ingress/"):
                self.assertEqual(namespace, "default")
            return self.cluster[resource]

        return ingress.plan(get, "node-a", current, CANDIDATE, HOST, state)

    def test_create_resume_repeat_and_remove(self):
        initial = copy.deepcopy(self.cluster)
        self.assertEqual(self.plan("absent"), {})
        plan = self.plan()
        self.assertEqual(self.cluster, initial)
        self.assertEqual(list(plan), ["IPAddressPool", "Service"])
        self.neighbor.assert_called_once_with("eth0", CANDIDATE)
        pool, service = plan.values()
        self.assertEqual(pool["spec"], {"addresses": [CANDIDATE + "/32"], "autoAssign": False})
        self.assertEqual(service["spec"]["loadBalancerIP"], CANDIDATE)
        self.assertEqual(service["spec"]["selector"], self.original["spec"]["selector"])
        self.assertFalse(service["spec"]["allocateLoadBalancerNodePorts"])
        self.assertFalse(any("nodePort" in p for p in service["spec"]["ports"]))
        self.cluster[POOLS].append(pool)
        self.assertEqual(list(self.plan()), ["Service"])
        self.assertEqual(list(self.plan("absent")), ["IPAddressPool"])
        self.neighbor.reset_mock()
        self.cluster["services"].append(service)
        service["status"] = {"loadBalancer": {"ingress": [{"ip": CANDIDATE}]}}
        self.assertEqual(self.plan(), {})
        self.assertEqual(list(self.plan("absent")), ["Service", "IPAddressPool"])
        self.neighbor.assert_not_called()

    def test_refuse_drift_or_foreign_resources_even_during_cleanup(self):
        pool, service = self.plan().values()
        self.cluster[POOLS].append(pool)
        self.cluster["services"].append(service)
        for target, change in (
            (pool["metadata"], {"labels": {}}),
            (pool["spec"], {"autoAssign": True}),
            (service["metadata"], {"labels": {ingress.OWNER: "different-uid"}}),
            (service["spec"], {"selector": {"app": "different"}}),
            (service, {"status": self.original["status"]}),
        ):
            with self.subTest(change=change), patch.dict(target, change):
                for state in ("present", "absent"):
                    with self.assertRaises(ValueError):
                        self.plan(state)
        self.cluster[POOLS].pop()
        with self.assertRaises(ValueError):
            self.plan("absent")

    def test_refuse_conflicts_before_lan_probe(self):
        for field in ("externalIPs", "clusterIPs"):
            service = {"metadata": {"namespace": "default", "name": "other"},
                       "spec": {"type": "ClusterIP", field: [CANDIDATE]}}
            with self.subTest(field=field), patch.dict(self.cluster, {"services": [self.original, service]}):
                with self.assertRaises(ValueError):
                    self.plan()
        for key in ("nodes", POOLS, ADS):
            with self.subTest(resource=key), patch.dict(self.cluster, {key: []}):
                with self.assertRaises(ValueError):
                    self.plan()
        with patch.dict(self.route["backend"]["service"], name="other"), self.assertRaises(ValueError):
            self.plan()
        self.neighbor.assert_not_called()

    def ready_trial(self):
        trial_pool, trial = copy.deepcopy(self.plan()).values()
        trial_pool["metadata"]["uid"] = "trial-pool"
        trial["metadata"]["uid"] = "trial-service"
        trial["status"] = {"loadBalancer": {"ingress": [{"ip": CANDIDATE}]}}
        self.cluster[POOLS].append(trial_pool)
        self.cluster["services"].append(trial)
        self.cluster["endpointslices.discovery.k8s.io"] = [
            {"metadata": {"namespace": "traefik", "labels": {"kubernetes.io/service-name": name}},
             "endpoints": [{"targetRef": {"uid": "traefik-pod"}, "conditions": {"ready": True}}]}
            for name in ("traefik", ingress.NAME)
        ]
        self.neighbor.reset_mock()
        return trial_pool, trial

    def test_migration_resumes_after_each_change(self):
        self.ready_trial()
        before = copy.deepcopy(self.cluster)
        steps = self.plan("migrate")["steps"]
        self.assertEqual(self.cluster, before)
        self.assertEqual([s["uid"] for s in steps],
                         ["original-uid", "ad", "trial-service", "trial-pool", "pool", "original-uid", "pool"])
        self.assertTrue(steps[-1]["verify_before"])
        pools = self.cluster[POOLS]
        for index, step in enumerate(steps):
            with self.subTest(step=step["title"]):
                group = {"service": "services", "ipaddresspool.metallb.io": POOLS,
                         "l2advertisement.metallb.io": ADS}[step["resource"].split("/")[0]]
                objects = self.cluster[group]
                obj, = [item for item in objects if item["metadata"]["uid"] == step["uid"]]
                self.assertEqual(step["namespace"], obj["metadata"]["namespace"])
                self.assertEqual(step["resource"].split("/")[1], obj["metadata"]["name"])
                if "patch" in step:
                    self.assertEqual(step["patch"]["metadata"]["uid"], step["uid"])
                    for field, update in step["patch"].items():
                        obj[field].update(copy.deepcopy(update))
                    if "loadBalancerIP" in step["patch"]["spec"]:
                        self.assertEqual(pools[0]["spec"]["addresses"],
                                         [f"{CURRENT}-{CURRENT}", f"{CANDIDATE}-{CANDIDATE}"])
                        with self.assertRaises(ValueError):
                            self.plan("migrate")
                        obj["status"]["loadBalancer"]["ingress"] = [{"ip": CANDIDATE}]
                else:
                    self.assertIn(step["uid"], ("trial-service", "trial-pool"))
                    objects.remove(obj)
                self.assertEqual(self.original["metadata"]["uid"], "original-uid")
                self.assertEqual(self.original["spec"]["ports"], before["services"][0]["spec"]["ports"])
                self.assertEqual(self.original["spec"]["externalIPs"], [CURRENT])
                self.assertEqual(self.plan("migrate")["steps"], steps[index + 1:])
        self.assertEqual(self.original["spec"]["loadBalancerIP"], CANDIDATE)
        self.assertEqual(pools[0]["spec"]["addresses"], [f"{CANDIDATE}-{CANDIDATE}"])
        self.assertEqual(self.cluster[ADS][0]["spec"], ingress.PRIMARY_ONLY)
        self.assertEqual(self.plan("migrate", current=CANDIDATE)["steps"], [])
        self.neighbor.assert_not_called()

    def test_migration_requires_matching_trial(self):
        with self.assertRaises(ValueError):
            self.plan("migrate")
        trial_pool, trial = self.ready_trial()
        endpoint = self.cluster["endpointslices.discovery.k8s.io"][1]["endpoints"][0]
        for target, change in (
            (trial_pool["metadata"], {"labels": {}}),
            (trial["metadata"], {"labels": {ingress.OWNER: "different-uid"}}),
            (self.cluster[POOLS][0]["metadata"], {"name": "foreign"}),
            (self.cluster[ADS][0]["metadata"], {"name": "foreign"}),
            (endpoint, {"targetRef": {"uid": "different-pod"}}),
            (endpoint, {"conditions": {"ready": False}}),
            (trial["status"]["loadBalancer"], {"ingress": []}),
            (self.original["metadata"], {"labels": {ingress.TRANSITION: "10.10.1.52"}}),
            (self.original["spec"], {"externalIPs": [CURRENT]}),
            (self.cluster[POOLS][0]["spec"], {"addresses": [f"{CURRENT}-{CURRENT}", f"{CANDIDATE}-{CANDIDATE}"]}),
        ):
            with self.subTest(change=change), patch.dict(target, change), self.assertRaises(ValueError):
                self.plan("migrate")
        self.cluster["services"].remove(trial)
        with self.assertRaises(ValueError):
            self.plan("migrate")
        self.neighbor.assert_not_called()


class ProbeTests(unittest.TestCase):
    def test_lan(self):
        nic = {"ifname": "eth0", "addr_info": [{"local": CURRENT, "prefixlen": 24}]}
        for candidate in (CURRENT, "10.10.1.0", "10.10.1.255", "10.10.2.1", "10.10.1.1"):
            with self.subTest(candidate=candidate), patch.object(
                ingress, "read", side_effect=[[nic], [{"gateway": "10.10.1.1"}]]
            ), self.assertRaises(ValueError):
                ingress.check_lan(CURRENT, candidate)

    @patch.object(ingress.time, "sleep")
    @patch.object(ingress.subprocess, "run")
    @patch.object(ingress, "read")
    def test_require_failed_resolution_and_no_ping_reply(self, read, run, sleep):
        pending = [{"state": ["INCOMPLETE"]}]
        failed = [{"state": ["FAILED"]}]
        found = [{"state": ["STALE"], "lladdr": "02:00:00:00:00:01"}]
        read.return_value = found
        with self.assertRaises(ValueError):
            ingress.check_neighbor("eth0", CANDIDATE)
        run.assert_not_called()
        for status, rows in ((0, failed), (2, failed), (1, pending), (1, found), (1, [])):
            with self.subTest(status=status, rows=rows), self.assertRaises(ValueError):
                read.side_effect = [[]] + [rows] * 5
                run.return_value.returncode = status
                ingress.check_neighbor("eth0", CANDIDATE)
        read.side_effect = [[], pending, failed]
        run.return_value.returncode = 1
        ingress.check_neighbor("eth0", CANDIDATE)
        sleep.assert_called_with(1)


if __name__ == "__main__":
    unittest.main()
