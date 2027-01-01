#!/usr/bin/env python3
"""Exercise worker enrollment offline. No SSH, real invitation or cluster."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch


ANSIBLE = Path(__file__).resolve().parents[1] / "ansible"
spec = importlib.util.spec_from_file_location("worker_host", ANSIBLE / "files/worker_host.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class HostTests(unittest.TestCase):
    def test_require_the_registered_worker_boot_and_locks(self):
        with tempfile.TemporaryDirectory() as path:
            data = Path(path)
            locks = data / "current/var/lock"
            locks.mkdir(parents=True)
            with self.assertRaises(SystemExit):
                host.check_role("empty", "", data)
            with self.assertRaises(SystemExit):
                host.check_role("fresh", "", data)
            (locks / "ha-cluster").touch()
            host.check_role("fresh", "", data)
            for lock in ["clustered.lock", "no-k8s-dqlite"]:
                with self.assertRaises(SystemExit):
                    host.check_role("member", "boot", data)
                (locks / lock).touch()
            with patch.object(Path, "read_text", return_value="boot\n"):
                host.check_role("member", "boot", data)
                with self.assertRaises(SystemExit):
                    host.check_role("member", "other", data)
                for lock in ["no-apiserver-proxy", "join-in-progress"]:
                    (locks / lock).touch()
                    with self.assertRaises(SystemExit):
                        host.check_role("member", "boot", data)
                    (locks / lock).unlink()

    def test_require_direct_lan_and_non_overlapping_subnet(self):
        address = "192.0.2.2"
        route = {"dev": "eth0", "prefsrc": address}
        iface = {"addr_info": [{"local": address, "prefixlen": 24}]}
        with patch.object(host, "ip_info") as ip_info, patch.object(host.socket, "create_connection") as connect, \
                patch.object(host.http.client, "HTTPConnection") as http:
            networks = ["10.1.0.0/16", "10.2.0.0/16"]
            for bad, ranges in [(route | {"gateway": "192.0.2.10"}, networks), (route, ["192.0.2.128/25"]),
                                (route | {"prefsrc": "192.0.2.3"}, networks)]:
                ip_info.side_effect = [[bad], [iface]]
                with self.assertRaises(SystemExit):
                    host.check_network(address, "192.0.2.1", ranges)
                connect.assert_not_called()
            ip_info.side_effect = [[route], [iface]]
            http.return_value.getresponse.return_value.status = 200
            host.check_network(address, "192.0.2.1", networks)
            self.assertEqual([call.args[0][1] for call in connect.call_args_list], [25000, 16443])
            http.return_value.request.assert_called_once_with("GET", "/v2/")


class Enrollment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name) / "ansible"
        root.mkdir()
        self.events = root / "events"
        self.events.touch()
        self.inventory = root / "inventory.yml"
        hosts = {name: {"ansible_host": "10.10.1." + str(i), "ansible_user": "operator", "k8s_node_name": name}
                 for i, name in enumerate(["first", "second", "third"], 1)}
        main = hosts.pop("first")
        main.update(kubedev_checkout=str(root / "deployed"), k8s_context="microk8s")
        self.inventory.write_text(json.dumps({"pi_cluster": {
            "vars": {"pi_registry": "10.10.1.1:32000", "pi_metallb_ip": "10.10.1.50"},
            "children": {"primary": {"hosts": {"first": main}}, "workers": {"hosts": hosts}},
        }}))
        for path in ["worker.yml", "worker-preflight.yml", "worker-verify.yml", "validate.yml",
                     "group_vars/pi_cluster.yml", "vars/placement.yml", "vars/worker.yml",
                     "tasks/worker_join.yml", "tasks/worker_target.yml", "tasks/worker_cluster.yml",
                     "tasks/worker_host.yml", "tasks/addon_settings.yml", "tasks/microk8s_settings.yml"]:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ANSIBLE / path, target)
        # Skip only the physical reverse TCP probe. All command tasks use a local stub.
        worker = root / "worker.yml"
        worker.write_text(worker.read_text().split("    - name: Confirm that the primary can reach")[0])
        (root / "tasks/identity.yml").write_text(json.dumps([{"ansible.builtin.assert": {
            "that": ["inventory_hostname in ['first', 'second']", "pi_microk8s_channel == '1.37/stable'"]}}]))
        (root / "tasks/cluster_identity.yml").write_text("[]")

        def facts(name, **values):
            file = root / (name + ".yml")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps([{"ansible.builtin.set_fact": values}]))

        facts("tasks/placement_check", pi_placement={"stdout_lines": []},
              pi_advertisements={"stdout": json.dumps({"items": [{"spec": {
                  "nodeSelectors": [{"matchLabels": {"kubedev.io/primary": "true"}}]}}]})})
        facts("roles/microk8s/tasks/read_snap", pi_snap_active=[1])
        facts("roles/microk8s/tasks/snap", pi_snap_install={"changed": True})

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path not in ("/first/proxyMode", "/second/proxyMode"):
                    self.send_error(404)
                    return
                phase = "primary"
                if self.path.startswith("/second/"):
                    phase = "member" if (root / "joined").exists() else "fresh"
                    with (root / "events").open("a") as log:
                        print("proxy", file=log)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"iptables" if (root / f"legacy-{phase}").exists() else b"nftables")

        server = HTTPServer(("127.0.0.1", 0), Proxy)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        proxy = Path("roles/microk8s/tasks/proxy.yml")
        (root / proxy).write_text((ANSIBLE / proxy).read_text().replace(
            "127.0.0.1:10249/", "127.0.0.1:%d/{{ inventory_hostname }}/" % server.server_port))

        facts("roles/pi_base/tasks/main", pi_packages={"changed": False}, pi_missing_flags={"stdout_lines": []},
              pi_controllers={"stdout": "memory"}, pi_clock={"stdout_lines": ["NTPSynchronized=yes"]})
        (root / "roles/registry_client/tasks").mkdir(parents=True)
        (root / "roles/registry_client/tasks/main.yml").write_text("[]")
        (root / "files").mkdir()
        common = f"""import json, sys
from pathlib import Path
root = Path({str(root)!r})
member = (root / 'joined').exists()
def record(event):
    with (root / 'events').open('a') as log:
        print(event, file=log)
"""
        (root / "files/worker_cluster.py").write_text(common + """
assert sys.argv[2:6] == ['first','10.10.1.1','second','10.10.1.2']
print(json.dumps(dict(member=member, boot_id='boot' if member else '',
                      networks=['10.1.0.0/16'], primary_uid='uid')))
""")
        (root / "files/worker_host.py").write_text(common + """
stage, worker, primary, boot, networks = sys.argv[1:]
assert (worker, primary) == ('10.10.1.2','10.10.1.1')
assert (stage == 'member') == member and (boot == 'boot') == member
record(stage)
if (root / 'stale').exists(): sys.exit(1)
""")
        (root / "timeout").write_text('#!/bin/sh\nshift\nexec "$@"\n')
        (root / "timeout").chmod(0o700)
        (root / "git").write_text(
            '#!/bin/sh\n[ "$*" = "-C ' + str(root / "deployed") + ' rev-parse --verify HEAD" ] || exit 1\n'
            "printf '%040d\\n' 1\n")
        (root / "git").chmod(0o700)
        self.fake = root / "microk8s"
        self.fake.write_text(f"#!{sys.executable}\n" + common + """
args = sys.argv[1:]
record(args[0])
connection = '10.10.1.1:25000/' + 'a' * 32 + '/' + 'b' * 12
if args[0] == 'add-node':
    assert args == ['add-node','--token-ttl','-1','--format','json'] and not member
    if (root / 'missing-check').exists(): connection = connection.rsplit('/',1)[0]
    print(json.dumps({'urls':['10.20.1.1:25000/other',connection]}))
elif args[0] == 'join':
    assert args == ['join',connection,'--worker'] and not member
    (root / 'joined').touch()
elif args != ['status','--wait-ready']: sys.exit(2)
""")
        self.fake.chmod(0o700)

    def play(self, *args, name="worker.yml", failure=False, **variables):
        self.events.write_text("")
        variables.update(ansible_connection="local", ansible_python_interpreter=sys.executable,
                         ansible_become=False, microk8s=str(self.fake))
        result = subprocess.run(["ansible-playbook", "-i", self.inventory, self.root / name,
                                 *args, "-e", json.dumps(variables)], cwd=self.root, timeout=60, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={"HOME": str(self.root), "PATH": str(self.root) + ":" + os.environ["PATH"],
                                     "ANSIBLE_SSH_EXECUTABLE": "/usr/bin/false", "ANSIBLE_LOCAL_TEMP": str(self.root)})
        self.assertNotIn("a" * 32, result.stdout)
        self.assertEqual(result.returncode == 0, not failure, result.stdout)
        return self.events.read_text().splitlines()

    def test_reject_unsafe_selection_before_worker_access(self):
        for options in ({}, {"pi_worker": "first"}, {"pi_worker": "workers"}, {"pi_worker": "second"},
                        {"pi_worker": "second", "pi_join_worker": "third"}):
            self.assertEqual(self.play(failure=True, **options), [])
        self.assertEqual(self.play("--check", name="worker-verify.yml", pi_worker="second", failure=True), [])
        (self.root / "stale").touch()
        self.assertEqual(self.play(pi_worker="second", pi_join_worker="second", failure=True), ["empty"])

    def test_reboot_preview_join_and_repeat(self):
        selection = dict(pi_worker="second", pi_join_worker="second")
        self.assertEqual(self.play("--check", pi_worker="second"), ["empty"])
        self.assertEqual(self.play(pi_missing_flags={"stdout_lines": ["cgroup_memory=1"]}, **selection), ["empty"])
        self.assertEqual(self.play(**selection), ["empty", "status", "fresh", "proxy", "add-node", "join", "member", "proxy"])
        self.assertEqual(self.play(**selection), ["member", "proxy"])
        self.assertEqual(self.play("--check", name="worker-verify.yml", pi_worker="second"), ["member", "proxy"])

    def test_require_nftables_before_invitation_and_after_join(self):
        selection = dict(pi_worker="second", pi_join_worker="second", failure=True)
        before_invitation = ["empty", "status", "fresh", "proxy"]
        for phase, events in [("primary", []), ("fresh", before_invitation),
                              ("member", before_invitation + ["add-node", "join", "member", "proxy"])]:
            marker = self.root / f"legacy-{phase}"
            marker.touch()
            self.assertEqual(self.play(**selection), events)
            marker.unlink()
        (self.root / "legacy-member").touch()
        self.assertEqual(self.play("--check", name="worker-verify.yml", pi_worker="second", failure=True),
                         ["member", "proxy"])

    def test_missing_certificate_check_never_joins(self):
        (self.root / "missing-check").touch()
        self.assertEqual(self.play(pi_worker="second", pi_join_worker="second", failure=True),
                         ["empty", "status", "fresh", "proxy", "add-node"])

    def test_tracker_opt_in_requires_matching_release_guard(self):
        root = self.root
        (root / "joined").touch()
        shutil.copyfile(ANSIBLE / "worker-nfs.yml", root / "worker-nfs.yml")
        role = root / "roles/nfs_csi/tasks/worker.yml"
        role.parent.mkdir(parents=True)
        role.write_text("[]")
        shutil.copyfile(ANSIBLE / "tasks/worker_nfs_probe.yml", root / "tasks/worker_nfs_probe.yml")
        (root / "tasks/worker_nfs_clients.yml").write_text("""
- ansible.builtin.set_fact:
    pi_nfs_membership:
      worker: second
      uid: worker-uid
      ip: 10.10.1.2
      verified: true
      tracker: "{{ existing_scope | default(none) }}"
""")
        fake = root / "kubectl"
        fake.write_text(f"#!{sys.executable}\n" + """
import json, sys
args = sys.argv[1:]
if args == ["get", "node", "second", "-o", "json"]:
    print(json.dumps({"metadata": {"uid": "worker-uid", "resourceVersion": "23",
                      "labels": {"kubernetes.io/hostname": "second", "node.kubernetes.io/microk8s-worker": "microk8s-worker"}},
                      "spec": {}, "status": {"addresses": [{"type": "InternalIP", "address": "10.10.1.2"}],
                                             "conditions": [{"type": "Ready", "status": "True"}]}}))
else:
    assert args[:5] == ["patch", "node", "second", "--type=merge", "-p"] and args[6:] == ["--dry-run=server"]
    metadata = json.loads(args[5])["metadata"]
    assert metadata["annotations"] == {"kubedev.io/nfs-verified": "worker-uid:10.10.1.2"}
    assert metadata["uid"] == "worker-uid" and metadata["resourceVersion"] == "23"
    with open("events", "a") as log:
        print(metadata["labels"]["kubedev.io/tracker-nfs"], file=log)
""")
        fake.chmod(0o700)
        source = root.parent / "scripts/check-placement.py"
        installed = root / "deployed/scripts/check-placement.py"
        source.parent.mkdir()
        installed.parent.mkdir(parents=True)
        shutil.copyfile(ANSIBLE.parent / "scripts/check-placement.py", source)
        installed.write_text("# old version\n")
        args = dict(name="worker-nfs.yml", pi_worker="second", pi_prepare_worker_nfs="second", kubectl=[str(fake)])
        events = ["member", "proxy"]
        jobs = {"pi_enable_tracker_jobs": "second"}
        full = {"pi_enable_tracker_nfs": "second"}
        self.assertEqual(self.play("--check", **args), events)
        for choice in (jobs, full):
            self.assertEqual(self.play("--check", failure=True, **args, **choice), events)
        shutil.copyfile(source, installed)
        self.assertEqual(self.play("--check", **args, **jobs), events + ["jobs"])
        self.assertEqual(self.play("--check", **args, **full), events + ["true"])
        self.assertEqual(self.play("--check", existing_scope="jobs", **args, **jobs), events)
        self.assertEqual(self.play("--check", existing_scope="jobs", **args), events)
        for conflict in (jobs | full, {"pi_enable_tracker_jobs": "third"},
                         full | {"existing_scope": "jobs"}, jobs | {"existing_scope": "true"}):
            self.assertEqual(self.play("--check", failure=True, **args, **conflict), events)


if __name__ == "__main__":
    unittest.main()
