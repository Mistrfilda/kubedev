#!/usr/bin/env python3
"""Test playbooks offline with synthetic inventories, files and simulated services."""

from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import shutil
from socketserver import UnixStreamServer
import subprocess
import sys
import tempfile
from threading import Thread
import unittest


ANSIBLE = Path(__file__).resolve().parents[1] / "ansible"
EXAMPLE = ANSIBLE / "inventory.example.yml"


def node(name):
    return {
        "ansible_host": f"{name}.example.invalid",
        "ansible_user": "operator",
        "k8s_node_name": name,
    }


class AnsibleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def check_playbook(self, inventory, playbook="validate.yml", *options, reject=False, reason=None):
        result = subprocess.run(
            ["ansible-playbook", "-i", inventory, *options, ANSIBLE / playbook],
            cwd=self.directory,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(self.directory),
                "ANSIBLE_LOCAL_TEMP": str(self.directory),
                "ANSIBLE_SSH_EXECUTABLE": "/usr/bin/false",
            },
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.assertEqual(2 if reject or reason else 0, result.returncode, result.stdout)
        if reason:
            self.assertIn(reason, result.stdout)
            self.assertNotIn("UNREACHABLE", result.stdout)
        elif reject:
            self.assertRegex(result.stdout, r"localhost\s+:.*failed=1", result.stdout)
        return result.stdout

    def test_public_example(self):
        self.check_playbook(EXAMPLE)
        for playbook in ("audit.yml", "bootstrap.yml", "apt.yml", "microk8s.yml", "primary.yml",
                         "disable-dashboard.yml", "maintenance.yml",
                         "site.yml", "uptime-kuma.yml", "nfs.yml", "placement.yml", "ingress-wifi.yml", "worker-preflight.yml",
                         "worker.yml", "worker-verify.yml", "worker-test.yml", "worker-nfs.yml", "headless.yml"):
            with self.subTest(playbook=playbook):
                self.check_playbook(EXAMPLE, playbook, "--syntax-check")

    def test_refuse_before_ssh(self):
        self.check_playbook(EXAMPLE, "audit.yml", "--check", reason="Use the private inventory")
        self.check_playbook(EXAMPLE, "bootstrap.yml", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "bootstrap.yml", "-e", "pi_configure_base=pi_b", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "bootstrap.yml", "-e", "pi_install_packages=pi_a pi_configure_base=pi_a",
                            reason="Preview with --check")
        self.check_playbook(EXAMPLE, "bootstrap.yml", "--check", reason="Use the private inventory")
        self.check_playbook(EXAMPLE, "microk8s.yml", "--check", reason="Check pi_microk8s_channel")
        self.check_playbook(EXAMPLE, "microk8s.yml", "--check", "-e", "pi_registry=192.0.2.1:32000",
                            reason="Use the private inventory")
        self.check_playbook(EXAMPLE, "microk8s.yml", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "microk8s.yml", "-e", "pi_install_microk8s=pi_b", reason="Preview with --check")
        for invalid in ("http://node-a:32000", "../node-a:32000", "node-a:65536"):
            self.check_playbook(EXAMPLE, "microk8s.yml", "--check", "-e", f"pi_registry={invalid}",
                                reason="Check pi_microk8s_channel")
        self.check_playbook(EXAMPLE, "primary.yml", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "primary.yml", "-e", "pi_enable_addons=pi_b", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "primary.yml", "--check", reason="Use the private inventory")
        self.check_playbook(EXAMPLE, "placement.yml", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "placement.yml", "-e", "pi_prepare_placement=pi_b", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "placement.yml", "--check", reason="Use the private inventory")
        for flags in ("", "pi_prepare_maintenance=pi_b", "pi_enable_jobs=pi_a pi_enable_retention=pi_a"):
            self.check_playbook(EXAMPLE, "maintenance.yml", *(["-e", flags] if flags else []),
                                reason="Preview with --check")
        self.check_playbook(EXAMPLE, "maintenance.yml", "--check", reason="Use the private inventory")
        for bad in ("/srv/kubedev/private.sh", "/var/tmp/../bad.sh", "/tmp/script%bad.sh"):
            self.check_playbook(EXAMPLE, "maintenance.yml", "--check", "-e", f"pi_vps_downloader={bad}",
                                reason="Check the GitHub clone URL")

    def test_kuma(self):
        self.check_playbook("localhost,", "save-kuma-login.yml", "--check")
        self.assertFalse((self.directory / ".config/kubedev/uptime-kuma-login.yml").exists())
        for flags in ("", "pi_apply_kuma=pi_b", "pi_export_kuma=pi_b", "pi_export_kuma=pi_a pi_apply_kuma=pi_a"):
            self.check_playbook(EXAMPLE, "uptime-kuma.yml", *(["-e", flags] if flags else []),
                                reason="Preview with --check")
        for flags in ("", "pi_export_kuma=pi_a", "pi_apply_kuma=pi_a"):
            self.check_playbook(EXAMPLE, "uptime-kuma.yml", "--check", *(["-e", flags] if flags else []),
                                reason="Use the private inventory")

        # Use the controller's Ansible and PyYAML, also when installed via Homebrew.
        test = self.directory / "controller.yml"
        test.write_text(json.dumps([{
            "hosts": "localhost", "gather_facts": False,
            "tasks": [{"ansible.builtin.command": {"argv": [
                "{{ ansible_playbook_python }}", "-IB", str(ANSIBLE.parent / "tools/test-uptime-kuma.py"),
            ]}}],
        }]))
        self.check_playbook(EXAMPLE, test)

    def test_apt_guards(self):
        for flags in ("", "pi_update_cache=pi_b", "pi_upgrade_packages=pi_b",
                      "pi_update_cache=pi_a pi_upgrade_packages=pi_a"):
            with self.subTest(flags=flags):
                self.check_playbook(EXAMPLE, "apt.yml", *(["-e", flags] if flags else []),
                                    reason="Preview with --check")
        for flags in ("", "pi_update_cache=pi_a", "pi_upgrade_packages=pi_a"):
            self.check_playbook(EXAMPLE, "apt.yml", *(["-e", flags] if flags else ["--check"]),
                                reason="Use the private inventory")

    def test_nfs_guards(self):
        for flags in ("", "pi_prepare_nfs=pi_b", "pi_test_nfs=pi_b", "pi_prepare_nfs=pi_a pi_test_nfs=pi_a",
                      "pi_prepare_oauth_nfs=pi_b", "pi_prepare_nfs=pi_a pi_prepare_oauth_nfs=pi_a"):
            self.check_playbook(EXAMPLE, "nfs.yml", *(["-e", flags] if flags else []),
                                reason="Preview with --check")
        for flags in (["--check"], ["-e", "pi_prepare_nfs=pi_a"], ["-e", "pi_test_nfs=pi_a"],
                      ["-e", "pi_prepare_oauth_nfs=pi_a"]):
            self.check_playbook(EXAMPLE, "nfs.yml", *flags, reason="Use the private inventory")

    def test_ingress_wifi_guards(self):
        playbook = "ingress-wifi.yml"
        interface = "pi_metallb_wifi_interface=wlan8"
        apply = "pi_prepare_wifi=pi_a"
        refusal = "Select the primary and its Wi-Fi interface before enabling promiscuous mode."
        for flags, settings in (
            ([], interface),
            ([], apply),
            ([], f"{interface} pi_prepare_wifi=pi_b"),
            (["--check"], f"{interface} pi_prepare_wifi=pi_b"),
            (["--check"], "pi_metallb_wifi_interface=eth0"),
            (["--check"], "pi_metallb_wifi_interface=wl"),
            (["--check"], "pi_metallb_wifi_interface=wl/invalid"),
            (["--check"], "pi_metallb_wifi_interface=wl12345678901234"),
        ):
            with self.subTest(flags=flags, settings=settings):
                self.check_playbook(EXAMPLE, playbook, *flags, "-e", settings, reason=refusal)
        for flags in (["--check"], ["--check", "-e", apply], ["-e", apply]):
            with self.subTest(flags=flags):
                self.check_playbook(EXAMPLE, playbook, *flags, "-e", interface, reason="Use the private inventory")

    def test_ingress_wifi_dispatcher(self):
        template = ANSIBLE / "roles/primary/templates/90-kubedev-metallb.j2"
        primary = "10.10.1.5"
        dispatcher = self.directory / "dispatcher"
        dispatcher.write_text(template.read_text()
                              .replace("{{ pi_metallb_wifi_interface }}", "wlan8")
                              .replace("{{ wifi_primary_ipv4 }}", primary)
                              .replace("/usr/sbin/ip", "./ip"))
        fake_ip = self.directory / "ip"
        fake_ip.write_text("""#!/bin/sh
case "$*" in
    '-o -4 address show dev wlan8') echo "8: wlan8 inet $TEST_ADDRESS/24 scope global wlan8" ;;
    *) echo "$*" >> calls ;;
esac
""")
        fake_ip.chmod(0o700)
        calls = self.directory / "calls"
        for device, event, address, enable in (
            ("wlan8", "up", primary, True),
            ("wlan8", "dhcp4-change", primary, True),
            ("wlan8", "down", primary, False),
            ("wlan9", "up", primary, False),
            ("wlan8", "up", primary + "1", False),
            ("wlan8", "dhcp4-change", "10.10.1.6", False),
        ):
            with self.subTest(device=device, event=event, address=address):
                calls.write_text("")
                subprocess.run(["/bin/sh", dispatcher, device, event], cwd=self.directory, check=True,
                               env={"PATH": str(self.directory), "TEST_ADDRESS": address})
                self.assertEqual(calls.read_text().splitlines(), ["link set dev wlan8 promisc on"] if enable else [])

    def test_site_guards(self):
        for flags in ("", "pi_prepare_primary=pi_b", "pi_prepare_primary=pi_a pi_install_packages=pi_a",
                      "pi_prepare_primary=pi_a pi_update_cache=pi_a", "pi_prepare_primary=pi_a pi_upgrade_packages=pi_a",
                      "pi_prepare_primary=pi_a pi_prepare_nfs=pi_a", "pi_prepare_primary=pi_a pi_test_nfs=pi_a",
                      "pi_prepare_primary=pi_a pi_prepare_oauth_nfs=pi_a",
                      "pi_prepare_primary=pi_a pi_enable_jobs=pi_a", "pi_prepare_primary=pi_a pi_enable_retention=pi_a"):
            with self.subTest(flags=flags):
                self.check_playbook(EXAMPLE, "site.yml", *(["-e", flags] if flags else []),
                                    reason="Preview with --check")
        for flags, reason in (
            ("pi_prepare_primary=pi_b", "Preview with --check"),
            ("pi_registry=invalid", "Check pi_microk8s_channel"),
            ("pi_registry=192.0.2.1:32000", "Check pi_registry and pi_metallb_ip"),
            ("pi_registry=192.0.2.1:32000 pi_metallb_ip=10.10.1.50 pi_vps_downloader=/srv/kubedev/bad.sh",
             "Check the GitHub clone URL"),
            ("pi_registry=192.0.2.1:32000 pi_metallb_ip=10.10.1.50", "Use the private inventory"),
        ):
            self.check_playbook(EXAMPLE, "site.yml", "--check", "-e", flags, reason=reason)

    def test_site_sequence(self):
        # Exercise the actual orchestration. Replace host operations with controller-only tasks.
        for path in [ANSIBLE / "site.yml", ANSIBLE / "validate.yml", ANSIBLE / "group_vars/pi_cluster.yml",
                     *(ANSIBLE / "tasks").glob("*.yml")]:
            target = self.directory / path.relative_to(ANSIBLE)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(path.read_text())

        stages = {
            "identity": {},
            "pi_base": {"pi_packages": {"changed": False}, "pi_controllers": {"stdout": "memory"},
                        "pi_missing_flags": {"stdout_lines": []}, "pi_clock": {"stdout_lines": ["NTPSynchronized=yes"]}},
            "microk8s": {"pi_snap_active": [1], "pi_admin": {"changed": False}},
            "cluster_identity": {},
            "registry_client": {},
            "primary": {},
            "maintenance": {"pi_checkout": {"stat": {"exists": True}}},
            "audit": {},
        }
        for name, facts in stages.items():
            path = self.directory / "tasks" / f"{name}.yml"
            if name not in ("identity", "cluster_identity", "audit"):
                path = self.directory / "roles" / name / "tasks/main.yml"
                path.parent.mkdir(parents=True)
            tasks = [{"ansible.builtin.debug": {"msg": f"fixture-{name}"}}]
            if facts:
                tasks.append({"ansible.builtin.set_fact": facts})
            if name == "maintenance":
                tasks.append({"ansible.builtin.assert": {"that": "pi_prepare_files"}})
            path.write_text(json.dumps(tasks))

        def run_site(*options, **settings):
            settings.update(pi_registry="192.0.2.1:32000", pi_metallb_ip="10.10.1.50")
            output = self.check_playbook(EXAMPLE, self.directory / "site.yml", *options, "-e", json.dumps(settings))
            if "pi_missing_flags" in settings or "pi_controllers" in settings:
                self.assertIn("manual reboot, rerun site.yml", output)
            return re.findall(r"fixture-(\w+)", output)

        order = list(stages)
        self.assertEqual(run_site("--check", pi_packages={"changed": True}), order[:2])
        self.assertEqual(run_site("--check", pi_clock={"stdout_lines": ["NTPSynchronized=no"]}), order[:2])
        self.assertEqual(run_site("--check", pi_controllers={"stdout": "cpu io"}), order[:2])
        self.assertEqual(run_site("--check", pi_clock={"stdout_lines": ["NTPSynchronized=no"]}), order[:2])
        self.assertEqual(run_site("--check", pi_controllers={"stdout": "cpu io"}), order[:2])
        self.assertEqual(run_site("--check", pi_snap_active=[]), order[:3])
        self.assertEqual(run_site("--check", pi_admin={"changed": True}), order[:3])
        self.assertEqual(run_site("--check", pi_checkout={"stat": {"exists": False}}), order[:-1])
        self.assertEqual(run_site("--check"), order)
        self.assertEqual(run_site(pi_prepare_primary="pi_a", pi_missing_flags={"stdout_lines": ["cgroup_memory=1"]}),
                         order[:2])
        self.assertEqual(run_site(pi_prepare_primary="pi_a", pi_packages={"changed": True},
                                  pi_admin={"changed": True}, pi_checkout={"stat": {"exists": False}}), order)
        self.assertEqual(run_site(pi_prepare_primary="pi_a"), order)

    def local_tasks(self, *files, environment=None, vars_files=(), **variables):
        tasks = ANSIBLE / "roles/pi_base/tasks"
        playbook = self.directory / "local.yml"
        playbook.write_text(json.dumps([{
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars_files": [str(path) for path in vars_files],
            "vars": {
                "ansible_python_interpreter": "{{ ansible_playbook_python }}",
                "ansible_become": False,
                **variables,
            },
            "environment": environment or {},
            "tasks": [{"ansible.builtin.import_tasks": str(tasks / name)} for name in files],
        }]))
        return playbook

    def test_nfs_storage(self):
        # Substitute the server and chart install. All kubectl and Helm calls go to a local fixture.
        root = self.directory / "ansible"
        role = root / "roles/nfs_csi"
        shutil.copytree(ANSIBLE / "roles/nfs_csi", role)
        server = root / "roles/nfs_server/tasks"
        server.mkdir(parents=True)
        (server / "main.yml").write_text('- debug: {msg: "server fixture"}\n')
        (server / "oauth.yml").write_text('- debug: {msg: "OAuth server fixture"}\n')
        (role / "tasks/install.yml").write_text('- debug: {msg: "install fixture"}\n')
        (self.directory / "storage").mkdir()
        shutil.copy(ANSIBLE.parent / "storage/nfs-smoke.yaml", self.directory / "storage")
        fake = self.directory / "microk8s"
        fake.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import json, sys
root = Path(__file__).parent
state = json.loads((root / "state").read_text())
args = sys.argv[1:]
def record(value):
    with (root / "writes").open("a") as out:
        print(json.dumps(value), file=out)

if args[0] == "helm3" and args[2] == "list":
    print(json.dumps(state.get("releases", [])))
elif args[:2] == ["get", "nodes"]:
    print(state.get("nodes", "node/pi"))
elif args[0] == "get":
    if args[1] in state:
        print(json.dumps(state[args[1]]))
elif args[0] == "create":
    data = sys.stdin.read()
    if not any(arg.startswith("--dry-run=") for arg in args):
        record(json.loads(data))
    elif "kind: Namespace" in data:
        print("namespace/kubedev-nfs-test\\npersistentvolumeclaim/nfs-smoke\\npod/nfs-writer\\npod/nfs-reader")
elif args[:3] != ["-n", "kube-system", "rollout"] and args[0] != "wait":
    sys.exit(1)
""")
        fake.chmod(0o700)
        fixture = root / "fixture.yml"
        fixture.write_text(json.dumps([{
            "hosts": "localhost", "connection": "local", "gather_facts": False,
            "vars": {"ansible_python_interpreter": "{{ ansible_playbook_python }}", "ansible_become": False,
                     "ansible_host": "192.0.2.1", "k8s_context": "test", "k8s_node_name": "pi",
                     "microk8s": str(fake), "kubectl": [str(fake)]},
            "roles": ["nfs_csi"],
        }]))

        def run(state, *options, reject=False):
            (self.directory / "state").write_text(json.dumps(state))
            writes = self.directory / "writes"
            writes.write_text("")
            output = self.check_playbook("localhost,", fixture, "-e", f"pi_nfs_kubelet={root}", *options, reject=reject)
            self.assertNotIn("192.0.2.1", output)
            return [json.loads(line) for line in writes.read_text().splitlines()]

        smoke = ("-e", "pi_test_nfs=localhost")
        self.assertEqual(run({}, "--check"), [])
        self.assertEqual(run({}, *smoke, reject=True), [])
        self.assertEqual(run({"nodes": "node/pi\nnode/worker"}, reject=True), [])
        self.assertEqual(run({"csidriver/nfs.csi.k8s.io": {}}, reject=True), [])
        storage_class, = run({})
        self.assertEqual(storage_class["metadata"], {"name": "nfs-shared"})
        self.assertEqual(storage_class["provisioner"], "nfs.csi.k8s.io")
        self.assertEqual(storage_class["reclaimPolicy"], "Retain")
        self.assertEqual(storage_class["parameters"]["share"], "/srv/kubedev-nfs")
        self.assertEqual(storage_class["parameters"]["server"], "192.0.2.1")
        configured = {
            "releases": [{"namespace": "kube-system", "status": "deployed", "chart": "csi-driver-nfs-4.13.6"}],
            "csidriver/nfs.csi.k8s.io": {}, "deployment/csi-nfs-controller": {}, "daemonset/csi-nfs-node": {},
            "storageclass/nfs-shared": storage_class,
        }
        self.assertEqual(run(configured), [])
        self.assertEqual(run(configured, "--check", *smoke), [])
        oauth = ("-e", "pi_prepare_oauth_nfs=localhost")
        self.assertEqual(run({}, *oauth, reject=True), [])
        self.assertEqual(run(configured, "--check", *oauth), [])
        pv, = run(configured, *oauth)
        self.assertEqual(pv["kind"], "PersistentVolume")
        self.assertEqual(pv["metadata"]["name"], "my-pt-oauth-nfs-pv")
        spec = pv["spec"]
        self.assertEqual(spec["nfs"], {"server": "192.0.2.1", "path": "/srv/kubedev-oauth", "readOnly": True})
        self.assertEqual(spec["claimRef"], {"name": "my-pt-oauth-nfs", "namespace": "default"})
        self.assertEqual(spec["storageClassName"], "")
        self.assertEqual(spec["persistentVolumeReclaimPolicy"], "Retain")
        self.assertEqual(spec["accessModes"], ["ReadOnlyMany"])
        self.assertIn("ro", spec["mountOptions"])
        pv["status"] = {"phase": "Available"}
        existing = {**configured, "pv/my-pt-oauth-nfs-pv": pv}
        self.assertEqual(run(existing, *oauth), [])
        pv["status"]["phase"] = "Bound"
        spec["claimRef"]["uid"] = "reserved"
        existing["pvc/my-pt-oauth-nfs"] = {
            "metadata": {"uid": "reserved"}, "status": {"phase": "Bound"},
            "spec": {"volumeName": "my-pt-oauth-nfs-pv"},
        }
        self.assertEqual(run(existing, *oauth), [])
        spec["nfs"]["readOnly"] = False
        self.assertEqual(run(existing, *oauth, reject=True), [])
        configured["pvc/nfs-smoke"] = {
            "metadata": {"uid": "fixture"}, "status": {"phase": "Bound"},
            "spec": {"storageClassName": "nfs-shared", "volumeName": "pvc-fixture"},
        }
        configured["pv"] = {"spec": {
            "claimRef": {"uid": "fixture", "name": "nfs-smoke", "namespace": "kubedev-nfs-test"},
            "persistentVolumeReclaimPolicy": "Retain",
            "csi": {"driver": "nfs.csi.k8s.io", "volumeAttributes": {
                "server": "192.0.2.1", "share": "/srv/kubedev-nfs", "subdir": "pvc-fixture"}},
        }}
        self.assertEqual([obj["kind"] for obj in run(configured, *smoke)],
                         ["Namespace", "PersistentVolumeClaim", "Pod", "Pod"])
        self.assertEqual(run({**configured, "namespace/kubedev-nfs-test": {}}, *smoke, reject=True), [])
        configured["pv"]["spec"]["csi"]["volumeAttributes"]["subdir"] = "foreign"
        self.assertEqual([obj["kind"] for obj in run(configured, *smoke, reject=True)],
                         ["Namespace", "PersistentVolumeClaim"])
        storage_class["reclaimPolicy"] = "Delete"
        self.assertEqual(run(configured, reject=True), [])

    def test_downloader(self):
        source = self.directory / "fixture.sh"
        source.write_text("synthetic downloader content\n")
        link = self.directory / "source-link"
        link.symlink_to(source)
        target = self.directory / "backups" / "download.sh"
        playbook = self.local_tasks(ANSIBLE / "roles/maintenance/tasks/downloader.yml",
                                    ansible_user=self.directory.owner(), pi_prepare_files=True,
                                    pi_job_status={"download": "missing"},
                                    pi_downloader_source=str(link), pi_vps_downloader=str(target),
                                    pi_backup_dir=str(target.parent))

        def copy_script(*options, reject=False):
            output = self.check_playbook("localhost,", playbook, "--diff", *options, reject=reject)
            self.assertNotIn(source.read_text().strip(), output)
            return output

        active = ("-e", json.dumps({"pi_job_status": {"download": "active"}}))
        copy_script(*active, reject=True)
        copy_script("--check")
        self.assertFalse(target.parent.exists())
        copy_script()
        self.assertFalse(target.is_symlink())
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        self.assertIn("changed=0", copy_script(*active))
        original = target.read_bytes()
        source.write_text("updated synthetic content\n")
        self.assertIn("changed=1", copy_script("--check"))
        self.assertEqual(target.read_bytes(), original)
        link.unlink()
        self.assertIn("changed=0", copy_script())
        self.assertEqual(target.read_bytes(), original)
        link.symlink_to(source)
        saved = target.rename(self.directory / "saved")
        target.symlink_to(saved)
        copy_script(reject=True)
        self.assertEqual(saved.read_bytes(), original)

    def test_checkout(self):
        origin = self.directory.resolve() / "origin"
        checkout = origin.parent / "checkout"
        (origin / "scripts").mkdir(parents=True)
        for name in ("consumers-monitoring.sh", "cleanup-vps-backups.py"):
            (origin / "scripts" / name).write_text("# fixture\n")
        for args in (["init", "-q"], ["add", "scripts"],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Fixture"]):
            subprocess.run(["git", *args], cwd=origin, check=True,
                           env={"HOME": str(self.directory), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"})
        playbook = self.local_tasks(ANSIBLE / "roles/maintenance/tasks/checkout.yml",
                                    ansible_user=self.directory.owner(), pi_prepare_files=True,
                                    pi_job_status={"monitor": "missing", "retention": "missing"},
                                    kubedev_repository=origin.as_uri(), kubedev_checkout=str(checkout))
        active = {"monitor": "missing", "retention": "active"}
        self.check_playbook("localhost,", playbook, "-e", json.dumps({"pi_job_status": active}),
                            reason="before restoring a missing checkout")
        self.check_playbook("localhost,", playbook, "--check")
        self.assertFalse(checkout.exists())
        self.check_playbook("localhost,", playbook)
        script = checkout / "scripts" / "consumers-monitoring.sh"
        self.assertEqual(script.read_text(), "# fixture\n")
        activate = ("-e", json.dumps({"pi_prepare_files": False}))
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook, *activate))
        script.write_text("# local edit\n")
        origin.rename(origin.parent / "offline")
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(script.read_text(), "# local edit\n")
        self.check_playbook("localhost,", playbook, *activate, reject=True)

    def test_schedules(self):
        role = ANSIBLE / "roles/maintenance"
        # All three commands resolve inside the test directory. No system crontab is used.
        crontab = self.directory / "crontab"
        crontab.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import sys
data = Path(__file__).with_name('jobs')
if sys.argv[1:] == ['-l']:
    print(data.read_text(), end='')
else:
    data.write_bytes(Path(sys.argv[1]).read_bytes())
""")
        crontab.chmod(0o700)
        for cmd, value in (("systemctl", "active"), ("timedatectl", "Europe/Prague")):
            path = self.directory / cmd
            path.write_text(f"#!/bin/sh\necho {value}\n")
            path.chmod(0o700)
        jobs = self.directory / "jobs"
        existing = "5 1 * * * unrelated-command\n*/5 * * * * sh /srv/kubedev/scripts/consumers-monitoring.sh\n"
        jobs.write_text(existing)
        playbook = self.local_tasks(role / "tasks/schedules.yml", role / "tasks/activate.yml",
                                    vars_files=[role / "vars/main.yml"], environment={"PATH": str(self.directory)},
                                    pi_timezone="Europe/Prague", kubedev_checkout="/srv/kubedev",
                                    pi_vps_downloader="/srv/backups/download.sh")
        retention = ("-e", "pi_enable_retention=localhost")
        self.check_playbook("localhost,", playbook, *retention, reject=True)
        preview = self.check_playbook("localhost,", playbook, "--check", "--diff")
        self.assertNotIn("unrelated-command", preview)
        self.assertEqual(jobs.read_text(), existing)
        self.check_playbook("localhost,", playbook)
        self.assertTrue(jobs.read_text().startswith(existing))
        self.assertIn("0 3 * * * sh /srv/backups/download.sh", jobs.read_text())
        self.assertNotIn("--apply", jobs.read_text())
        self.check_playbook("localhost,", playbook, *retention)
        current = jobs.read_text()
        self.assertIn("0 4 * * * /usr/bin/python3", current)
        self.assertIn("--backup-dir /srv/backups --apply", current)
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook, *retention))
        self.assertEqual(jobs.read_text(), current)
        duplicate = current + "0 1 * * * sh /srv/backups/download.sh\n"
        jobs.write_text(duplicate)
        self.check_playbook("localhost,", playbook, reject=True)
        self.assertEqual(jobs.read_text(), duplicate)

    def test_apt(self):
        # Only the simulated apt-get is on the task PATH. No sudo or system package manager.
        apt = self.directory / "apt-get"
        apt.write_text("""#!/bin/sh
echo "$*" >> "$PATH/calls"
case "$*" in
    *update) [ ! -f "$PATH/fail" ] || exit 100 ;;
    *--simulate*)
        if [ ! -f "$PATH/current" ]; then
            echo 'Inst curl [1] (2 private-source.invalid:stable [arm64])'
            echo 'Conf curl (2 Debian:stable [arm64])'
        fi ;;
    *upgrade) echo 'Setting up curl (2) ...' ;;
    *) exit 1 ;;
esac
""")
        apt.chmod(0o700)
        playbook = self.local_tasks(ANSIBLE / "tasks/apt.yml", environment={"PATH": str(self.directory)})
        calls = self.directory / "calls"

        def verify(expected, *options, reject=False):
            calls.write_text("")
            output = self.check_playbook("localhost,", playbook, *options, reject=reject)
            self.assertNotIn("private-source.invalid", output)
            self.assertEqual(calls.read_text().splitlines(), expected)
            return output

        update = "--error-on=any update"
        simulate = "--simulate --no-remove upgrade"
        upgrade = "--yes --no-remove -o Dpkg::Options::=--force-confold upgrade"
        apply = ("-e", "pi_upgrade_packages=localhost")
        preview = verify([simulate], "--check")
        self.assertIn("changed=1", preview)
        self.assertIn("curl", preview)
        verify([simulate], "--check", *apply)
        verify([update, simulate], "-e", "pi_update_cache=localhost")
        verify([update, simulate, upgrade], *apply)
        (self.directory / "fail").touch()
        verify([update], *apply, reject=True)
        (self.directory / "fail").unlink()
        (self.directory / "current").touch()
        self.assertIn("changed=0", verify([simulate], "--check"))
        verify([update, simulate], *apply)

    def test_clock(self):
        # Only the temporary directory is on the task PATH. Never use the host's clock.
        clock = self.directory / "timedatectl"
        clock.write_text("""#!/bin/sh
case "$1" in
    set-timezone|set-ntp) echo "$*" >> "$PATH/changes" ;;
    show) printf '%s\\n' Timezone=Europe/Prague NTP=yes NTPSynchronized=yes ;;
    *) exit 1 ;;
esac
""")
        clock.chmod(0o700)
        changes = self.directory / "changes"

        def clock_playbook(*lines):
            return self.local_tasks("clock.yml", environment={"PATH": str(self.directory)},
                                    pi_timezone="Europe/Prague", pi_clock={"stdout_lines": lines})

        playbook = clock_playbook("Timezone=UTC", "NTP=no")
        self.assertIn("changed=1", self.check_playbook("localhost,", playbook, "--check"))
        self.assertFalse(changes.exists())
        self.assertIn("changed=2", self.check_playbook("localhost,", playbook))
        expected = ["set-timezone Europe/Prague", "set-ntp true"]
        self.assertEqual(changes.read_text().splitlines(), expected)

        playbook = clock_playbook("Timezone=Europe/Prague", "NTP=yes", "NTPSynchronized=no")
        self.assertIn("Clock not synchronized", self.check_playbook("localhost,", playbook, "--check"))
        playbook = clock_playbook("Timezone=Europe/Prague", "NTP=yes", "NTPSynchronized=yes")
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(changes.read_text().splitlines(), expected)

    def test_headless(self):
        self.check_playbook(EXAMPLE, "headless.yml", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "headless.yml", "-e", "pi_headless=pi_b", reason="Preview with --check")
        self.check_playbook(EXAMPLE, "headless.yml", "--check", reason="Use the private inventory")

        # Model a partially provisioned Pi. Only the stub is on the task PATH.
        systemctl = self.directory / "systemctl"
        systemctl.write_text("""#!/bin/sh
case "$1" in
    get-default)
        if test -f "$PATH/console"; then echo multi-user.target; else echo graphical.target; fi ;;
    set-default)
        test "$2" = multi-user.target || exit 1
        echo "$*" >> "$PATH/changes"
        : > "$PATH/console" ;;
    list-unit-files)
        echo 'ssh.service enabled enabled'
        for unit in cups.socket bluetooth.service; do
            if test -f "$PATH/$unit.mask"; then echo "$unit masked enabled"; else echo "$unit enabled enabled"; fi
        done ;;
    show)
        if test "$2" = -p; then
            if test -f "$PATH/custom"; then echo DropInPaths=/etc/systemd/system/cups.socket.d/custom.conf; fi
            exit 0
        fi
        echo LoadState=loaded
        if test -f "$PATH/$2.stop"; then echo ActiveState=inactive; else echo ActiveState=active; fi ;;
    is-enabled)
        if test -f "$PATH/$2.mask"; then echo masked; exit 1; else echo enabled; fi ;;
    mask|stop)
        echo "$*" >> "$PATH/changes"
        : > "$PATH/$2.$1" ;;
    *) exit 1 ;;
esac
""")
        systemctl.chmod(0o700)
        playbook = self.local_tasks("headless.yml", environment={"PATH": str(self.directory)})
        changes = self.directory / "changes"
        custom = self.directory / "custom"
        custom.touch()
        self.check_playbook("localhost,", playbook, reject=True)
        custom.unlink()
        self.assertIn("changed=2", self.check_playbook("localhost,", playbook, "--check"))
        self.assertFalse(changes.exists())
        self.check_playbook("localhost,", playbook)
        expected = ["set-default multi-user.target", "mask cups.socket", "stop cups.socket",
                    "mask bluetooth.service", "stop bluetooth.service"]
        self.assertEqual(changes.read_text().splitlines(), expected)
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(changes.read_text().splitlines(), expected)

    def test_worker_calico_interfaces(self):
        # Use the role's configuration with a private destination and stub both system tools.
        role = ANSIBLE / "roles/pi_base"
        dest = self.directory / "calico.conf"
        variables = self.directory / "worker-vars.yml"
        variables.write_text((role / "vars/main.yml").read_text().replace(
            "/etc/NetworkManager/conf.d/90-kubedev-calico.conf", str(dest)))
        self.assertIn(str(dest), variables.read_text())
        for name, command in {
            "systemctl": 'test -f "$PATH/active" || exit 3',
            "nmcli": 'echo "$*" >> "$PATH/reloads"',
        }.items():
            stub = self.directory / name
            stub.write_text("#!/bin/sh\n" + command + "\n")
            stub.chmod(0o700)
        playbook = self.local_tasks("worker_network.yml", vars_files=[variables],
                                    environment={"PATH": str(self.directory)})
        reloads = self.directory / "reloads"
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        (self.directory / "active").touch()
        self.assertIn("changed=1", self.check_playbook("localhost,", playbook, "--check"))
        self.assertFalse(dest.exists())
        self.assertFalse(reloads.exists())
        self.check_playbook("localhost,", playbook)
        self.assertEqual(dest.read_text(), "# Managed by kubedev\n[keyfile]\nunmanaged-devices+=interface-name:cali*\n")
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        dest.write_text("custom\n")
        self.check_playbook("localhost,", playbook, reason="Review the existing Calico drop-in")
        self.assertEqual(dest.read_text(), "custom\n")
        dest.unlink()
        dest.symlink_to(variables)
        self.check_playbook("localhost,", playbook, reason="Review the existing Calico drop-in")
        self.assertTrue(dest.is_symlink())
        self.assertEqual(reloads.read_text().splitlines(), ["general reload conf"])

    def test_memory_cgroups(self):
        cmdline = self.directory / "cmdline.txt"
        playbook = self.local_tasks("inspect_cmdline.yml", "update_cmdline.yml", pi_cmdline_path=str(cmdline))

        base = "console=tty1 root=PARTUUID=1234-02 rootfstype=ext4 rootwait"
        flags = ["cgroup_enable=memory", "cgroup_memory=1"]
        cmdline.write_text(base + "\n")
        preview = self.check_playbook("localhost,", playbook, "--check")
        self.assertIn("changed=1", preview)
        self.assertEqual(cmdline.read_text(), base + "\n")
        self.assertFalse(list(self.directory.glob("cmdline.txt.*")))

        backups = set()
        for existing in ("", *flags):
            with self.subTest(existing=existing):
                original = (base + " " + existing).rstrip() + "\n"
                cmdline.write_text(original)
                self.check_playbook("localhost,", playbook)
                result = cmdline.read_text()
                self.assertEqual(len(result.splitlines()), 1)
                self.assertTrue(result.startswith(original.rstrip()))
                self.assertCountEqual(result.split(), base.split() + flags)
                current = set(self.directory.glob("cmdline.txt.*"))
                self.assertEqual(len(current - backups), 1)
                backup, = current - backups
                self.assertNotIn(":", backup.name)  # VFAT rejects the default HH:MM:SS timestamp.
                self.assertEqual(backup.read_text(), original)
                backups = current

        before_repeat = cmdline.read_text()
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(cmdline.read_text(), before_repeat)
        self.assertEqual(set(self.directory.glob("cmdline.txt.*")), backups)
        for suffix in (" cgroup_memory=0\n", " cgroup_disable=memory\n", " cgroup_memory=1 cgroup_memory=1\n",
                       " cgroup_enable=memory\r\n", " cgroup_enable=cpu,memory\n", "\nquiet\n"):
            with self.subTest(suffix=suffix):
                cmdline.write_text(base + suffix)
                self.check_playbook("localhost,", playbook, reject=True)
                self.assertEqual(cmdline.read_bytes(), (base + suffix).encode())

    def test_microk8s_snap(self):
        channel = "1.37/stable"
        active = {"name": "microk8s", "status": "active", "version": "v1.37.4",
                  "tracking-channel": channel, "confinement": "classic"}
        previous = active | {"version": "v1.36.2", "tracking-channel": "1.36/stable"}
        inactive = dict(previous, status="installed")
        calls = self.directory / "calls"
        snap = self.directory / "snap"
        snap.write_text('#!/bin/sh\nset -e\n'
                        '/bin/cp "$PATH/snap-data/common/.microk8s.yaml" "$PATH/launch-at-install"\n'
                        'echo "$*" >> "$PATH/calls"\n')
        snap.chmod(0o700)
        revisions = None

        class Snapd(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path != "/v2/snaps?snaps=microk8s&select=all":
                    self.send_error(404)
                    return
                if revisions == "unavailable":
                    self.send_error(503)
                    return
                result = revisions
                if result is None:
                    result = [active] if calls.exists() else []
                body = json.dumps({"type": "sync", "status-code": 200, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        # Keep the socket path below the macOS limit even with a long TMPDIR.
        socket_dir = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(socket_dir.cleanup)
        socket = str(Path(socket_dir.name) / "snapd.sock")
        server = UnixStreamServer(socket, Snapd)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        data = self.directory / "snap-data"
        override = self.directory / "microk8s.yaml"
        launch = data / "common/.microk8s.yaml"
        playbook = self.local_tasks(ANSIBLE / "roles/microk8s/tasks/snap.yml",
                                    environment={"PATH": str(self.directory)},
                                    pi_microk8s_channel=channel, pi_snapd_socket=socket, pi_snap_data=str(data),
                                    pi_snap_launch_overrides=[str(override)])
        preview = self.check_playbook("localhost,", playbook, "--check")
        self.assertIn("changed=1", preview)
        self.assertIn("nftables", preview)
        self.assertFalse(data.exists())
        override.write_text("custom configuration\n")
        self.check_playbook("localhost,", playbook, reason="Existing MicroK8s data")
        self.assertEqual(override.read_text(), "custom configuration\n")
        self.assertFalse(data.exists())
        override.unlink()
        self.assertFalse(calls.exists())
        self.check_playbook("localhost,", playbook)
        self.assertEqual((self.directory / "launch-at-install").read_text(), """version: 0.1.0
extraKubeletArgs:
  --cluster-domain: cluster.local
  --cluster-dns: 10.152.183.10
extraKubeProxyArgs:
  --proxy-mode: nftables
addons:
  - name: dns
""")
        self.assertEqual(launch.stat().st_mode & 0o777, 0o600)
        launch.write_text("existing configuration\n")
        revisions = [inactive, active]
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(launch.read_text(), "existing configuration\n")

        for revisions in ([inactive], [previous], [active | {"tracking-channel": "1.36/stable"}],
                          [dict(active, version="v1.36.2")], "unavailable", []):
            with self.subTest(revisions=revisions):
                self.check_playbook("localhost,", playbook, reject=True)
        self.assertEqual(launch.read_text(), "existing configuration\n")
        self.assertEqual(calls.read_text().splitlines(), [f"install microk8s --classic --channel={channel}"])

    def test_registry_client(self):
        endpoint = "node-a.example.invalid:32000"
        directory = self.directory / endpoint
        hosts = directory / "hosts.toml"
        playbook = self.local_tasks(ANSIBLE / "roles/registry_client/tasks/main.yml",
                                    pi_certs_dir=str(self.directory), pi_registry=endpoint,
                                    pi_registry_group=str(os.getgid()))
        preview = self.check_playbook("localhost,", playbook, "--check", "--diff")
        self.assertNotIn(endpoint, preview)
        self.assertFalse(directory.exists())
        self.check_playbook("localhost,", playbook)
        original = hosts.read_text()
        self.assertIn(f'server = "http://{endpoint}"', original)
        self.assertIn('capabilities = ["pull", "resolve"]', original)
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        formatted = "# Local formatting\n" + original.replace(" = ", "=")
        hosts.write_text(formatted)
        self.assertIn("changed=0", self.check_playbook("localhost,", playbook))
        self.assertEqual(hosts.read_text(), formatted)

        custom = original.replace('"resolve"', '"push"')
        hosts.write_text(custom)
        self.check_playbook("localhost,", playbook, reason="Review the existing hosts.toml")
        self.assertEqual(hosts.read_text(), custom)
        preserved = directory / "original.toml"
        hosts.rename(preserved)
        hosts.symlink_to(preserved)
        self.check_playbook("localhost,", playbook, reason="Check the MicroK8s certs.d")
        self.assertEqual(preserved.read_text(), custom)

    def test_primary_addons(self):
        fake = self.directory / "microk8s"
        calls = self.directory / "enabled"
        scenario = self.directory / "scenario"
        fake.write_text(f"#!{sys.executable}\n" + r"""
import json
from pathlib import Path
import sys

root = Path(__file__).parent
scenario = (root / "scenario").read_text()
calls = root / "enabled"
enabled = {"dns", "hostpath-storage", "helm3", "metrics-server", "registry"}
core = enabled | {"community", "metallb", "ingress"}
if scenario == "fresh":
    enabled.clear()
if calls.exists():
    enabled.update(line.split(":")[0] for line in calls.read_text().splitlines())
if scenario == "conflict" or (scenario == "late-conflict" and "metallb" in enabled):
    enabled.add("ingress")
if scenario == "community":
    core.add("dashboard")
    enabled.update(["community", "traefik"])
if scenario == "helm":
    core.remove("community")
if scenario == "incomplete":
    core.remove("registry")

catalog = dict.fromkeys(sorted(core), "core")
if "community" in enabled:
    catalog["traefik"] = "community"

args = sys.argv[1:]
if args == ["status", "--format", "yaml"]:
    addons = [
        {"name": name, "repository": repo, "status": "enabled" if name in enabled else "disabled"}
        for name, repo in catalog.items()
    ]
    print(json.dumps({"addons": addons}))
elif len(args) == 2 and args[0] == "enable":
    with calls.open("a") as output:
        print(args[1], file=output)
    name = args[1].split(":")[0]
    if name not in catalog or name in enabled:
        raise SystemExit("Unknown or already enabled add-on")
elif args[0] == "kubectl":
    if "rollout" in args:
        if "deployment/traefik" in args:
            (root / "rollout").touch()
    else:
        resource = args[args.index("get") + 1]
        ip = "192.0.2.50"
        pool = {"metadata": {"namespace": "metallb-system", "name": "default-addresspool"},
                "spec": {"addresses": [ip + "-" + ip]}}
        responses = {
            "nodes": "192.0.2.1",
            "pvc": "persistentvolumeclaim/registry-claim" if "name" in args else "Bound/microk8s-hostpath",
            "crd": "customresourcedefinition/ipaddresspools.metallb.io",
            "ipaddresspools.metallb.io": json.dumps({"items": [pool]}) if "json" in args else ip + "-" + ip,
            "service": "32000",
            "storageclass": "microk8s.io/hostpath",
            "ingressclasses": "traefik=traefik.io/ingress-controller" if scenario == "helm" else "",
            "deployments,daemonsets": "traefik/traefik=traefik/traefik" if scenario == "helm" else "",
            "services": "traefik/traefik" if scenario == "helm" else "",
        }
        if resource == "service/traefik":
            assert scenario == "helm" and "traefik" in args
            (root / "checked-address").touch()
            print(json.dumps({"metadata": {}, "spec": {"type": "LoadBalancer"},
                              "status": {"loadBalancer": {"ingress": [{"ip": ip}]}}}))
        else:
            print(responses[resource])
else:
    raise SystemExit("Unexpected MicroK8s command")
""")
        fake.chmod(0o700)
        playbook = self.local_tasks(ANSIBLE / "roles/primary/tasks/addons.yml",
                                    environment={"PATH": str(self.directory)},
                                    pi_microk8s_bin=str(fake), pi_metallb_ip="192.0.2.50",
                                    pi_node_ips=["192.0.2.1"], pi_pool_ranges=[],
                                    pi_registry_claim="persistentvolumeclaim/registry-claim",
                                    pi_ingress_classes=[], pi_traefik_present=False,
                                    pi_traefik_controllers=[], pi_other_balancers=[])
        for problem in ("incomplete", "conflict"):
            with self.subTest(scenario=problem):
                scenario.write_text(problem)
                self.check_playbook("localhost,", playbook, reject=True)
                self.assertFalse(calls.exists())

        scenario.write_text("normal")
        self.check_playbook("localhost,", playbook, "-e", "pi_metallb_ip=192.0.2.1", reject=True)
        self.check_playbook("localhost,", playbook, "-e", '{"pi_other_balancers":["test/other"]}', reject=True)
        self.assertFalse(calls.exists())
        preview = self.check_playbook("localhost,", playbook, "--check")
        self.assertRegex(preview, r"changed=[1-9]")
        self.assertFalse(calls.exists())

        scenario.write_text("late-conflict")
        self.check_playbook("localhost,", playbook, reject=True)
        self.assertEqual(calls.read_text().splitlines(), ["metallb:192.0.2.50-192.0.2.50"])

        scenario.write_text("helm")
        enabled = calls.read_text().splitlines()
        existing = {"pi_traefik_present": True, "pi_ingress_classes": ["traefik=traefik.io/ingress-controller"],
                    "pi_traefik_controllers": ["traefik/traefik=traefik/traefik"]}
        self.check_playbook("localhost,", playbook, "-e", json.dumps(existing), reject=True)
        existing["pi_pool_ranges"] = ["192.0.2.50-192.0.2.50"]
        for conflict in (
            {"pi_node_ips": ["192.0.2.1", "192.0.2.50"]},
            {"pi_traefik_present": False},
            {"pi_ingress_classes": []},
            {"pi_ingress_classes": existing["pi_ingress_classes"] + ["public=traefik.io/ingress-controller"]},
            {"pi_traefik_controllers": ["traefik/traefik=other/other"]},
            {"pi_traefik_controllers": existing["pi_traefik_controllers"] + ["ingress/extra=ingress/extra"]},
        ):
            self.check_playbook("localhost,", playbook, "-e", json.dumps(existing | conflict), reject=True)
        for catalog in ("helm", "community"):
            scenario.write_text(catalog)
            repeat = self.check_playbook("localhost,", playbook, "-e", json.dumps(existing))
            self.assertIn("changed=0", repeat)
        self.assertEqual(enabled, calls.read_text().splitlines())

        # A fresh primary can wait for Helm. A release must be checked even without the community catalog.
        playbook = playbook.rename(self.directory / "addons.yml")
        (self.directory / "tasks").mkdir()
        shutil.copyfile(ANSIBLE / "tasks/traefik.yml", self.directory / "tasks/traefik.yml")
        role = ANSIBLE / "roles/primary/tasks"
        verify = self.local_tasks(role / "inspect.yml", role / "addons.yml", role / "verify.yml",
                                  kubectl=[str(fake), "kubectl"], pi_microk8s_bin=str(fake), pi_metallb_ip="192.0.2.50")
        for state in ("normal", "helm"):
            scenario.write_text(state)
            self.assertIn("changed=0", self.check_playbook("localhost,", verify, "--check"))
            for check in ("rollout", "checked-address"):
                self.assertEqual((self.directory / check).exists(), state == "helm")

        calls.rename(self.directory / "previous-run")
        scenario.write_text("fresh")
        self.check_playbook("localhost,", playbook, "-e", '{"pi_registry_claim":""}')
        self.assertEqual(calls.read_text().splitlines(), [
            "dns", "hostpath-storage", "helm3", "metrics-server", "registry",
            "metallb:192.0.2.50-192.0.2.50",
        ])

    def test_disable_dashboard(self):
        play = "disable-dashboard.yml"
        self.check_playbook(EXAMPLE, play, reason="Preview with --check")
        self.check_playbook(EXAMPLE, play, "-e", "pi_disable_dashboard=pi_b", reason="Preview with --check")
        self.check_playbook(EXAMPLE, play, "--check", reason="Use the private inventory")

        root = self.directory
        for path in (play, "validate.yml", "roles/primary/tasks/status.yml"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ANSIBLE / path, root / path)
        (root / "tasks").mkdir()
        for name in ("identity", "cluster_identity"):
            (root / f"tasks/{name}.yml").write_text("[]")
        fake = root / "microk8s"
        fake.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import json, sys

root = Path(__file__).parent
disabled = root / "disabled"
args = sys.argv[1:]
if args == ["status", "--format", "yaml"]:
    state = {"dashboard": not disabled.exists(), "metrics-server": True, "ingress": False}
    print(json.dumps({"addons": [{"name": name, "repository": "core", "status": "enabled" if on else "disabled"}
                                for name, on in state.items()]}))
elif args == ["disable", "dashboard"]:
    disabled.touch(exist_ok=False)
else:
    assert args[0] == "kubectl" and "kube-system" in args
    if "rollout" in args:
        assert "deployment/metrics-server" in args
    elif "get" in args and "--ignore-not-found" in args:
        if "clusterrolebinding/heapster" in args:
            if (root / "legacy").exists():
                print("service/heapster")
        else:
            assert "service/kubernetes-dashboard" in args and disabled.exists()
    else:
        raise SystemExit("Unexpected command")
""")
        fake.chmod(0o700)
        settings = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable,
                    "microk8s": str(fake), "pi_disable_dashboard": "pi_a"}

        def run(*options, reason=None):
            return self.check_playbook(EXAMPLE, root / play, *options, "-e", json.dumps(settings), reason=reason)

        (root / "legacy").touch()
        run(reason="service/heapster")
        (root / "legacy").unlink()
        self.assertRegex(run("--check"), r"pi_a\s+:.*changed=1")
        self.assertFalse((root / "disabled").exists())
        self.assertRegex(run(), r"pi_a\s+:.*changed=1")
        self.assertTrue((root / "disabled").exists())
        self.assertRegex(run(), r"pi_a\s+:.*changed=0")

    def test_metallb_placement(self):
        # Exercise the actual placement play with a local node and a simulated Kubernetes API.
        root = self.directory / "ansible"
        tasks = root / "tasks"
        tasks.mkdir(parents=True)
        (root / "vars").mkdir()
        shutil.copyfile(ANSIBLE / "vars/placement.yml", root / "vars/placement.yml")
        for path in ("validate.yml", "placement.yml", "tasks/addon_settings.yml",
                     "tasks/placement_check.yml", "tasks/traefik.yml"):
            shutil.copyfile(ANSIBLE / path, root / path)
        for check in ("identity", "cluster_identity"):
            (tasks / f"{check}.yml").write_text("[]")
        scripts = self.directory / "scripts"
        scripts.mkdir()
        (scripts / "hostpath.py").write_text("# simulated")
        (scripts / "check-placement.py").write_text(
            f"from pathlib import Path\nif not Path({str(root / 'label')!r}).exists(): print('label-primary')\n")
        fake = root / "microk8s"
        fake.write_text(f"#!{sys.executable}\n" + """
from pathlib import Path
import json, sys
root = Path(__file__).parent
state = json.loads((root / 'state').read_text())
args = sys.argv[1:]
preview = '--dry-run=server' in args
if 'get' in args:
    resource = args[args.index('get') + 1]
    assert '-A' in args if resource != 'service/traefik' else 'traefik' in args
    print(json.dumps(state[resource]))
elif 'label' in args or 'patch' in args:
    action = 'patch' if 'patch' in args else 'label'
    with (root / 'calls').open('a') as log:
        print(action, 'preview' if preview else 'apply', file=log)
    if action == 'label':
        assert 'kubedev.io/primary=true' in args
        if not preview: (root / 'label').touch()
    else:
        assert preview or (root / 'label').exists()
        assert 'metallb-system' in args and 'l2advertisement.metallb.io/default-advertise-all-pools' in args
        assert '--type=merge' in args and '--patch-file=/dev/stdin' in args
        patch = json.load(sys.stdin)
        assert patch == {'metadata': {'uid': 'original', 'resourceVersion': '7'},
                         'spec': {'nodeSelectors': [{'matchLabels': {'kubedev.io/primary': 'true'}}]}}
        if not preview:
            state['l2advertisements.metallb.io']['items'][0]['spec'] = patch['spec']
            (root / 'state').write_text(json.dumps(state))
elif 'rollout' not in args:
    sys.exit(1)
""")
        fake.chmod(0o700)
        address = "10.10.1.50"
        pool = {"metadata": {"namespace": "metallb-system", "name": "default-addresspool"},
                "spec": {"addresses": [f"{address}-{address}"]}}
        service = {"metadata": {}, "spec": {"type": "LoadBalancer"},
                   "status": {"loadBalancer": {"ingress": [{"ip": address}]}}}
        ad = {"metadata": {"namespace": "metallb-system", "name": "default-advertise-all-pools",
                           "uid": "original", "resourceVersion": "7"}}
        state = {"ipaddresspools.metallb.io": {"items": [pool]}, "service/traefik": service,
                 "l2advertisements.metallb.io": {"items": [ad]}}
        settings = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable,
                    "microk8s": str(fake), "pi_metallb_ip": address, "pi_prepare_placement": "pi_a"}
        calls = root / "calls"

        def run(*options, reason=None):
            return self.check_playbook(EXAMPLE, root / "placement.yml", *options,
                                       "-e", json.dumps(settings), reason=reason)

        for key, bad, reason in [
            ("l2advertisements.metallb.io", {"items": [ad, ad]}, "Expected only the default"),
            ("l2advertisements.metallb.io", {"items": [ad | {"spec": {"interfaces": ["eth0"]}}]},
             "Expected only the default"),
            ("ipaddresspools.metallb.io", {"items": [pool, pool]}, "Check the MetalLB pool"),
            ("service/traefik", service | {"spec": service["spec"] | {"externalIPs": ["10.10.1.1"]}},
             "Inspect the Traefik Service"),
            ("service/traefik", service | {"metadata": {"labels": {"kubedev.io/ingress-transition": address}}},
             "Inspect the Traefik Service"),
        ]:
            with self.subTest(resource=key, bad=bad):
                (root / "state").write_text(json.dumps(state | {key: bad}))
                run(reason=reason)
                self.assertFalse(calls.exists())
        (root / "state").write_text(json.dumps(state))
        run("--check")
        self.assertEqual(calls.read_text().splitlines(), ["label preview", "patch preview"])
        self.assertFalse((root / "label").exists())
        self.assertEqual(json.loads((root / "state").read_text()), state)
        calls.unlink()
        run()
        self.assertEqual(calls.read_text().splitlines(), ["label apply", "patch apply"])
        calls.unlink()
        self.assertRegex(run("--check"), r"pi_a\s+:.*changed=0")
        self.assertFalse(calls.exists())

    def test_cluster_topology(self):
        first = dict(node("node-a"), kubedev_checkout="/srv/kubedev", k8s_context="microk8s")
        second = node("node-b")
        primary = {"pi_a": first}
        workers = {"pi_b": second}
        cases = [
            ("one worker", primary, workers, False),
            ("two workers", primary, {**workers, "pi_c": node("node-c")}, False),
            ("missing primary", {}, workers, True),
            ("two primaries", {**primary, "pi_b": {**first, **second}}, {}, True),
            ("overlapping roles", primary, primary, True),
            ("duplicate address", primary, {"pi_b": dict(second, ansible_host=first["ansible_host"])}, True),
            ("duplicate name", primary, {"pi_b": dict(second, k8s_node_name="node-a")}, True),
            ("missing worker settings", primary, {"pi_b": {}}, True),
            ("relative checkout", {"pi_a": dict(first, kubedev_checkout="kubedev")}, workers, True),
            ("IPv4", {"pi_a": dict(first, ansible_host="192.0.2.1")}, workers, False),
            ("invalid IPv4", {"pi_a": dict(first, ansible_host="192.0.2.999")}, workers, True),
            ("loopback", {"pi_a": dict(first, ansible_host="127.0.0.1")}, workers, True),
            ("local name", {"pi_a": dict(first, ansible_host="localhost.")}, workers, True),
        ]
        for label, leaders, members, reject in cases:
            with self.subTest(case=label):
                groups = {"primary": {"hosts": leaders}, "workers": {"hosts": members}}
                inventory = self.directory / "inventory.yml"
                inventory.write_text(json.dumps({"all": {"children": {"pi_cluster": {"children": groups}}}}))
                self.check_playbook(inventory, reject=reject)


if __name__ == "__main__":
    unittest.main()
