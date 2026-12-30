#!/usr/bin/env python3
"""Exercise MariaDB maintenance against fake commands and temporary data only."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

MOCK_COMMANDS = {
	"microk8s", "docker", "id", "hostname", "flock", "readlink", "du", "df",
	"sha256sum", "tar", "sleep", "timeout", "mv",
}


def write_state(root, state):
	path = root / f"state.{os.getpid()}.tmp"
	path.write_text(json.dumps(state))
	path.replace(root / "state.json")


def manifest_image(project, workload):
	with (project / "deployment" / f"{workload}-deployment.yaml").open() as manifest:
		return next(line.split("image:", 1)[1].strip() for line in manifest if line.lstrip().startswith(("image:", "- image:")))


def storage_response(resource, state):
	case = state["case"]
	node = "node-a"
	uid = "other-pvc" if case == "pvc_changed" else "original-pvc"
	if resource == "nodes":
		print(node, "other-node" if case == "node_changed" else "node-uid",
		      "other" if case == "hostname_changed" else node,
		      "" if case == "missing_label" else "true", "",
		      "False" if case == "not_ready" else "True", "true" if case == "cordoned" else "", sep="\t")
		if case != "single_node":
			print("worker", "worker-uid", node if case == "ambiguous_hostname" else "worker",
			      "true" if case == "duplicate_label" else "", "", "True", "", sep="\t")
	elif resource == "pvc/mariadb-pvc":
		print(json.dumps({
			"metadata": {"name": "mariadb-pvc", "namespace": "default", "uid": uid},
			"spec": {"volumeName": "pvc-" + uid, "storageClassName": "microk8s-hostpath"},
			"status": {"phase": "Bound"},
		}))
	elif resource == "pv/pvc-" + uid:
		names = ["worker"] if case == "remote_pv" else [node]
		if case == "multiple_owners":
			names.append("worker")
		terms = [{"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "In", "values": names}]}]
		if case == "alternate_term":
			terms.append({"matchExpressions": [{"key": "role", "operator": "Exists"}]})
		changed = case == "pv_changed" or (case == "changed_while_stopping" and not state["db_replicas"])
		path = state["data_dir"].replace("original-pvc", uid)
		print(json.dumps({
			"metadata": {"name": "pvc-" + uid, "uid": "other-volume" if changed else "pv-uid"},
			"spec": {
				"storageClassName": "microk8s-hostpath",
				"claimRef": {"name": "mariadb-pvc", "namespace": "default", "uid": "unrelated" if case == "bad_claim_uid" else uid},
				"hostPath": {"path": path + "-wrong" if case == "wrong_path" else path},
				"nodeAffinity": {} if case == "missing_affinity" else {"required": {"nodeSelectorTerms": terms}},
			},
			"status": {"phase": "Bound"},
		}))
	elif resource == "statefulset/mariadb":
		print("sts-uid", state["db_replicas"], "true" if state["version"].startswith("11.") else "",
		      "other" if case == "wrong_template" else "mariadb-pvc", "/var/lib/mysql", sep="\t")
	elif resource == "pods":
		if state["db_replicas"] and case != "missing_pod":
			claim = "wrong" if case == "wrong_claim" else "mariadb-pvc"
			print("mariadb-0", "worker" if case == "wrong_pod" else node, claim, "sts-uid", claim, "/var/lib/mysql", sep="\t")
		if case == "extra_writer":
			print("other", node, "mariadb-pvc", "job-uid", "", "", sep="\t")
	else:
		raise AssertionError(resource)


def mock_command(name, args):
	root = Path(os.environ["MARIADB_TEST_ROOT"])
	state = json.loads((root / "state.json").read_text())
	case = state["case"]
	with (root / "calls.jsonl").open("a") as log:
		log.write(json.dumps([name, *args]) + "\n")
	if name == "id":
		print("501" if case == "not_root" else "0")
	elif name == "hostname":
		print("worker" if case == "wrong_host" else "node-a")
	elif name == "flock":
		return 1 if case == "locked" else 0
	elif name == "readlink":
		print(Path(args[-1]).resolve())
	elif name == "du":
		print("1024\t" + args[-1])
	elif name == "df":
		print("Filesystem 1024-blocks Used Available Capacity Mounted-on")
		print(f"mock 99999999 1000 {10 if case == 'disk_full' else 9999999} 1% /")
	elif name == "sleep":
		time.sleep(0.15)
	elif name == "timeout":
		os.execv(args[1], args[1:])
	elif name == "sha256sum":
		if args[0] == "--check":
			expected, filename = Path(args[1]).read_text().strip().split("  ", 1)
			return 0 if hashlib.sha256(Path(filename).read_bytes()).hexdigest() == expected else 1
		print(hashlib.sha256(Path(args[0]).read_bytes()).hexdigest() + "  " + args[0])
	elif name == "tar":
		if "-cpf" in args:
			if case == "backup_error":
				return 12
			with tarfile.open(args[args.index("-cpf") + 1], "w") as archive:
				archive.add(args[args.index("-C") + 1], arcname=".")
		elif "-tf" in args:
			with tarfile.open(args[args.index("-tf") + 1]) as archive:
				assert archive.getmembers()
		else:
			if case == "restore_error":
				return 13
			with tarfile.open(args[args.index("-xpf") + 1]) as archive:
				archive.extractall(args[args.index("-C") + 1], filter="data")
	elif name == "mv":
		if case == "install_error" and ".restore." in Path(args[0]).name:
			return 14
		shutil.move(args[0], args[1])
	elif name == "docker":
		if args[0] == "build" and case == "build_error":
			return 15
	elif name == "microk8s":
		if args[0] == "ctr":
			return 16 if case == "pull_error" else 0
		assert args[:3] == ["kubectl", "--context=microk8s", "--namespace=default"]
		cmd = args[3:]
		if cmd[0] == "get":
			resource = cmd[1]
			if resource in ("nodes", "pvc/mariadb-pvc") or resource.startswith("pv/") or ".metadata.uid" in cmd[-1] or ".spec.nodeName" in cmd[-1]:
				storage_response(resource, state)
			elif resource.startswith("statefulset/"):
				print(state["db_replicas"] if "replicas" in cmd[-1] else state["image"])
			elif resource.startswith("deployment/"):
				print(state["php" if "php-" in resource else "nginx"])
			elif resource == "cronjobs":
				print("\n".join(k for k, suspended in state["cronjobs"].items() if not suspended))
			elif resource == "jobs":
				state["job_polls"] += 1
				write_state(root, state)
				if case == "jobs_stuck" or (case == "jobs_finish" and state["job_polls"] < 3):
					print("php-consumer-job")
			elif resource == "pods":
				selectors = [x for x in cmd if x.startswith("--selector=")]
				if not selectors:
					if case == "orphan_job":
						print("php-orphan-pod")
				elif case == "pod_api_error":
					return 17
				else:
					selector = selectors[0].split("=", 1)[1]
					key = {"app=mariadb": "db_replicas", "app=my-pt-php-app": "php", "app=my-pt-nginx-app": "nginx"}[selector]
					if state[key] or (case == "pod_stuck" and key == "db_replicas"):
						print("pod/test-pod")
			else:
				raise AssertionError(cmd)
		elif cmd[0] == "patch":
			if cmd[1] == "cronjob":
				state["cronjobs"][cmd[2]] = json.loads(cmd[-1])["spec"]["suspend"]
			elif cmd[1] == "pv":
				assert cmd[2] == "pvc-original-pvc" and "--type=json" in cmd
				assert [op["value"] for op in json.loads(cmd[-1])] == ["pv-uid", "original-pvc", "Retain"]
			write_state(root, state)
		elif cmd[0] == "scale":
			replicas = int(cmd[-1].split("=")[1])
			for workload in cmd[2:-1]:
				key = {"mariadb": "db_replicas", "php-deployment": "php", "nginx-deployment": "nginx"}[workload]
				state[key] = replicas
			write_state(root, state)
		elif cmd[0] == "wait":
			return 18 if case == "pod_stuck" else 0
		elif cmd[0] == "logs":
			if "--follow" in cmd:
				while json.loads((root / "state.json").read_text())["db_replicas"]:
					time.sleep(0.02)
				if case != "unclean_shutdown":
					print("mariadbd: Shutdown complete", flush=True)
			else:
				print("MariaDB ready for connections")
		elif cmd[0] == "apply":
			if case == "apply_error":
				return 19
			state["image"] = manifest_image(root / "project", "mariadb")
			state["version"] = "11.4.13-MariaDB" if case != "wrong_version" else "11.4.12-MariaDB"
			state["db_replicas"] = 1
			Path(state["data_dir"], "ibdata1").write_text("upgraded-data")
			write_state(root, state)
		elif cmd[0] == "rollout":
			if case == "interrupt" and state["version"].startswith("11."):
				(root / "interrupt-ready").touch()
				time.sleep(20)
			return 20 if case == "rollout_error" and "statefulset/mariadb" in cmd else 0
		elif cmd[0] == "exec":
			if "php" in cmd:
				if state["version"].startswith("11.") and case == "app_error":
					return 21
				count = 42 if case == "table_mismatch" and state["version"].startswith("11.") else 43
				print(state["version"] + "\t" + str(count))
			elif "healthcheck.sh" in cmd:
				return 22 if case == "health_error" and state["version"].startswith("11.") else 0
			else:
				print(state["version"])
		elif cmd[:2] == ["set", "image"]:
			state["image"] = cmd[-1].split("=", 1)[1]
			state["version"] = "10.5.26-MariaDB"
			write_state(root, state)
		else:
			raise AssertionError(cmd)
	return 0


class Fixture:
	def __init__(self, folder, project, case="ok", php=1, nginx=1):
		self.root = Path(folder).resolve()
		self.project = self.root / "project"
		for directory in ["scripts", "docker/mysql", "deployment"]:
			(self.project / directory).mkdir(parents=True, exist_ok=True)
		for name in ["upgrade-mariadb.sh", "deploy-mariadb.sh", "build-mariadb.sh", "check-mariadb-storage.py"]:
			shutil.copyfile(project / "scripts" / name, self.project / "scripts" / name)
		helper = (project / "scripts/hostpath.py").read_text()
		(self.project / "scripts/hostpath.py").write_text(helper.replace("/var/snap/microk8s/common/default-storage", str(self.root / "storage")))
		(self.project / "docker/mysql/Dockerfile").write_text("FROM mariadb:11.4.13\n")
		self.registry = manifest_image(project, "my-portfolio-tracker-php").split("/")[0]
		self.image = f"{self.registry}/my-mariadb:11.4.13"
		(self.project / "deployment/mariadb-deployment.yaml").write_text(f"- image: {self.image}\n")
		self.data = self.root / "storage/default-mariadb-pvc-pvc-original-pvc"
		self.data.mkdir(parents=True)
		(self.data / "ibdata1").write_text("original-data")
		self.original_cronjobs = {"php-consumer": False, "php-download": False, "php-already-paused": True, "unrelated": False}
		write_state(self.root, {"case": case, "db_replicas": 1, "php": php, "nginx": nginx, "cronjobs": self.original_cronjobs, "image": "localhost:32000/my-mariadb:1.0", "version": "10.5.26-MariaDB", "data_dir": str(self.data), "job_polls": 0})
		self.bin = self.root / "bin"
		self.bin.mkdir()
		(self.bin / "python3").symlink_to(sys.executable)
		mock_source = "#!" + sys.executable + "\n" + Path(__file__).read_text().split("\n", 1)[1]
		for name in MOCK_COMMANDS:
			path = self.bin / name
			path.write_text(mock_source)
			path.chmod(0o755)
		self.env = {"PATH": str(self.bin) + ":/usr/bin:/bin", "MARIADB_TEST_ROOT": str(self.root), "MARIADB_STATE_ROOT": str(self.root / "runs"), "MARIADB_JOB_TIMEOUT": "2" if case in {"jobs_stuck", "orphan_job"} else "1800"}

	def run(self, *args, script="upgrade-mariadb.sh"):
		return subprocess.run(["/bin/bash", str(self.project / "scripts" / script), *args], env=self.env, capture_output=True, text=True, timeout=25)

	def state(self):
		return json.loads((self.root / "state.json").read_text())

	def set_case(self, case):
		state = self.state()
		state["case"] = case
		write_state(self.root, state)

	def run_dir(self):
		return next((self.root / "runs").glob("upgrade.*"))

	def calls(self):
		return [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]

	def mutations(self):
		return [call[4:] for call in self.calls() if call[0] == "microk8s" and len(call) > 4 and call[1] == "kubectl" and call[4] in {"apply", "patch", "scale", "set"}]


def assert_success(result):
	assert result.returncode == 0, result.stdout + result.stderr


def main():
	project = Path(__file__).resolve().parents[1]
	checks = 0
	def check(name, test):
		nonlocal checks
		with tempfile.TemporaryDirectory(prefix="mariadb-test-") as folder:
			test(folder)
		checks += 1
		print("PASS", name, flush=True)

	def registry_images(folder):
		fixture = Fixture(folder, project)
		assert fixture.registry.endswith(":32000") and not fixture.registry.startswith(("localhost:", "127."))
		for workload in ("mariadb", "rabbitmq"):
			assert manifest_image(project, workload).startswith(fixture.registry + "/")
		assert_success(fixture.run(script="build-mariadb.sh"))
		assert ["docker", "push", fixture.image] in fixture.calls()
	check("publish MariaDB to the same LAN registry as the StatefulSets and Tracker", registry_images)

	def reject_mismatched_images(folder):
		fixture = Fixture(folder, project)
		for image in ("localhost:32000/my-mariadb:11.4.13", "other.invalid:32000/my-mariadb:11.4.13",
		              f"{fixture.registry}/another-image:11.4.13", f"{fixture.registry}/my-mariadb:11.4.12"):
			(fixture.project / "deployment/mariadb-deployment.yaml").write_text(f"- image: {image}\n")
			for script in ("build-mariadb.sh", "deploy-mariadb.sh", "upgrade-mariadb.sh"):
				result = fixture.run(script=script)
				assert result.returncode != 0 and "manifest image" in result.stderr, result.stderr
		assert not any(call[0] in ("docker", "microk8s") for call in fixture.calls())
	check("reject unexpected registry, repository or tag before build, deploy or upgrade", reject_mismatched_images)

	def success(folder, php=1, nginx=1, case="ok"):
		fixture = Fixture(folder, project, case, php, nginx)
		original_image = fixture.state()["image"]
		assert_success(fixture.run())
		state = fixture.state()
		assert state["image"] == fixture.image
		assert any(call[:2] == ["microk8s", "ctr"] and call[-1] == fixture.image for call in fixture.calls())
		assert (state["php"], state["nginx"], state["db_replicas"]) == (php, nginx, 1)
		assert state["cronjobs"] == fixture.original_cronjobs
		assert state["version"] == "11.4.13-MariaDB"
		assert (fixture.run_dir() / "result").read_text().strip() == "completed"
		assert (fixture.run_dir() / "datadir.tar").stat().st_mode & 0o077 == 0
		assert all(not (cmd[0] == "apply" and "volumes" in cmd[-1]) for cmd in fixture.mutations())
		assert_success(fixture.run("rollback", str(fixture.run_dir())))
		assert fixture.state()["image"] == original_image
		assert fixture.state()["cronjobs"] == fixture.original_cronjobs
		assert (fixture.state()["php"], fixture.state()["nginx"]) == (php, nginx)
		assert (fixture.data / "ibdata1").read_text() == "original-data"
		assert any(fixture.data.parent.glob("*.failed.*"))

	check("two-node upgrade and full rollback", success)
	check("single-node upgrade and full rollback", lambda f: success(f, case="single_node"))
	check("preserve zero application replicas", lambda f: success(f, 0, 0))
	check("preserve multiple application replicas", lambda f: success(f, 2, 3))
	check("wait for running jobs", lambda f: success(f, case="jobs_finish"))

	for case in [
		"not_root", "wrong_host", "locked", "disk_full", "pull_error", "missing_affinity",
		"ambiguous_hostname", "hostname_changed", "multiple_owners", "remote_pv", "alternate_term",
		"bad_claim_uid", "wrong_path", "missing_label", "duplicate_label", "missing_pod",
		"wrong_pod", "wrong_claim", "extra_writer", "wrong_template", "symlink", "not_ready", "cordoned",
	]:
		def preflight(folder, case=case):
			fixture = Fixture(folder, project, case)
			if case == "symlink":
				other = fixture.data.with_name("elsewhere")
				fixture.data.rename(other)
				fixture.data.symlink_to(other)
			assert fixture.run().returncode != 0
			assert not fixture.mutations()
			if case not in ("disk_full", "pull_error"):
				assert not any(call[:2] == ["microk8s", "ctr"] for call in fixture.calls())
		check("preflight: " + case, preflight)

	def deploy_without_label(folder):
		fixture = Fixture(folder, project, "missing_label", 0, 0)
		state = fixture.state()
		state.update(db_replicas=0, cronjobs={})
		write_state(fixture.root, state)
		result = fixture.run(script="deploy-mariadb.sh")
		assert result.returncode != 0 and "primary" in result.stderr, result.stderr
		assert not fixture.mutations()
	check("direct deploy rejects missing primary label", deploy_without_label)

	def stopped_rollback(folder):
		fixture = Fixture(folder, project, "changed_while_stopping")
		assert fixture.run().returncode != 0
		assert fixture.state()["db_replicas"] == 0
		assert not (fixture.run_dir() / "backup-ready").exists()
		assert not any(call[0] == "tar" for call in fixture.calls())
		before = len(fixture.mutations())
		for case in ("missing_affinity", "remote_pv", "pv_changed", "node_changed", "extra_writer"):
			fixture.set_case(case)
			assert fixture.run("rollback", str(fixture.run_dir())).returncode != 0
			assert len(fixture.mutations()) == before
		fixture.set_case("ok")
		assert_success(fixture.run("rollback", str(fixture.run_dir())))
		assert fixture.state()["db_replicas"] == 1
		assert fixture.state()["cronjobs"] == fixture.original_cronjobs
	check("stop before backup on changed PV and recover a stopped database only on its owner", stopped_rollback)

	for case in ["jobs_stuck", "orphan_job", "pod_api_error", "pod_stuck", "unclean_shutdown", "backup_error", "apply_error", "rollout_error", "health_error", "wrong_version", "app_error", "table_mismatch"]:
		def failure(folder, case=case):
			fixture = Fixture(folder, project, case)
			result = fixture.run()
			assert result.returncode != 0, case
			assert "rollback" in result.stderr, result.stderr
			if case in {"jobs_stuck", "orphan_job", "pod_api_error", "pod_stuck", "unclean_shutdown", "backup_error"}:
				assert not any(cmd[0] == "apply" for cmd in fixture.mutations())
			fixture.set_case("ok")
			before = len(fixture.mutations())
			assert fixture.run().returncode != 0
			assert len(fixture.mutations()) == before
			assert_success(fixture.run("rollback", str(fixture.run_dir())))
			assert fixture.state()["version"] == "10.5.26-MariaDB"
			assert fixture.state()["cronjobs"] == fixture.original_cronjobs
			assert (fixture.state()["php"], fixture.state()["nginx"]) == (1, 1)
			assert (fixture.data / "ibdata1").read_text() == "original-data"
		check("failure and recovery: " + case, failure)

	for signum in [signal.SIGTERM, signal.SIGHUP]:
		def interrupted_upgrade(folder, signum=signum):
			fixture = Fixture(folder, project, "interrupt")
			process = subprocess.Popen(["/bin/bash", str(fixture.project / "scripts/upgrade-mariadb.sh")], env=fixture.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
			try:
				deadline = time.monotonic() + 20
				while not (fixture.root / "interrupt-ready").exists():
					assert process.poll() is None, process.communicate()
					assert time.monotonic() < deadline, "Upgrade did not reach the interruption point."
					time.sleep(0.02)
				os.killpg(process.pid, signum)
				stdout, stderr = process.communicate(timeout=5)
				assert process.returncode != 0, stdout + stderr
				assert "rollback" in stderr, stderr
				assert (fixture.run_dir() / "result").read_text().strip() == "failed"
			finally:
				if process.poll() is None:
					os.killpg(process.pid, signal.SIGKILL)
					process.communicate()
			fixture.set_case("ok")
			assert_success(fixture.run("rollback", str(fixture.run_dir())))
			assert fixture.state()["version"] == "10.5.26-MariaDB"
			assert fixture.state()["cronjobs"] == fixture.original_cronjobs
			assert (fixture.data / "ibdata1").read_text() == "original-data"
		check("interrupted upgrade: " + signum.name, interrupted_upgrade)

	for case in ["restore_error", "install_error"]:
		def interrupted_restore(folder, case=case):
			fixture = Fixture(folder, project)
			assert_success(fixture.run())
			fixture.set_case(case)
			assert fixture.run("rollback", str(fixture.run_dir())).returncode != 0
			fixture.set_case("ok")
			assert_success(fixture.run("rollback", str(fixture.run_dir())))
			assert (fixture.data / "ibdata1").read_text() == "original-data"
		check("repeat interrupted rollback: " + case, interrupted_restore)

	for case in ["corrupt_backup", "pvc_changed", "pv_changed", "node_changed", "legacy_state"]:
		def invalid_restore(folder, case=case):
			fixture = Fixture(folder, project)
			assert_success(fixture.run())
			if case == "corrupt_backup":
				with (fixture.run_dir() / "datadir.tar").open("ab") as archive:
					archive.write(b"corrupted")
			elif case == "legacy_state":
				(fixture.run_dir() / "pv-uid").unlink()
				(fixture.run_dir() / "node-uid").unlink()
			else:
				fixture.set_case(case)
			before = len(fixture.mutations())
			assert fixture.run("rollback", str(fixture.run_dir())).returncode != 0
			assert len(fixture.mutations()) == before
			assert (fixture.data / "ibdata1").read_text() == "upgraded-data"
			assert (fixture.run_dir() / "result").read_text().strip() == "completed"
		check("reject unsafe restore: " + case, invalid_restore)

	def build_failure(folder):
		fixture = Fixture(folder, project, "build_error")
		assert fixture.run(script="build-mariadb.sh").returncode != 0
		assert not any(call[:2] == ["docker", "push"] for call in fixture.calls())
	check("failed build never pushes", build_failure)
	print(f"{checks} scenarios passed; no real Docker or Kubernetes calls were made.")


if __name__ == "__main__":
	name = Path(sys.argv[0]).name
	if name in MOCK_COMMANDS:
		sys.exit(mock_command(name, sys.argv[1:]))
	main()
