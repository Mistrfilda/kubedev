#!/usr/bin/env python3
"""Offline controller tests, run with Ansible's Python by tools/test-ansible.py."""

from copy import deepcopy
import json
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ansible/roles/uptime_kuma/action_plugins"))
from kuma_sync import ActionModule, Invalid, normalize, plan, private_config


def fixture():
    common = dict(active=1, interval=1200, retryInterval=1800, maxretries=0, notifications=[], weight=2000)
    page = dict(slug="status", title="Example", description=None, icon="", theme="auto",
                autoRefreshInterval=300, showTags=0, customCSS=None, footerText=None, showPoweredBy=1,
                rssTitle=None, analyticsId=None, analyticsScriptUrl=None, analyticsType=None,
                showCertificateExpiry=0, showOnlyLastHeartbeat=0, domainNameList=[],
                groups=[dict(id=40, name="Checks", monitors=[dict(name="Jobs", sendUrl=0, url=None)])])
    return dict(unsupported=0, otp_required=0, notifications=[
        dict(name="Chat", id=33, isDefault=1, config=dict(type="discord", applyExisting=True,
                                                       discordWebhookUrl="https://example.invalid/mock-sensitive")),
    ], monitors=[
        dict(common, id=22, name="Consumer", type="push", options=dict(pushToken="mock-sensitive"),
             notifications=["Chat"], parent="Jobs"),
        dict(common, id=11, name="Jobs", type="group", options={}, parent=None),
    ], pages=[page])


class ControllerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        mock_home = patch.object(Path, "home", return_value=home)
        mock_home.start()
        self.addCleanup(mock_home.stop)
        self.path = home / ".config/kubedev/uptime-kuma.yml"
        self.login = self.path.with_name("uptime-kuma-login.yml")
        self.path.parent.mkdir(parents=True, mode=0o700)
        self.document, self.ids = normalize(fixture())
        self.raw = fixture()
        self.writes = []
        self.variables = dict(inventory_hostname="node", k8s_context="test", kuma_pod={"rc": 0},
                              pi_export_kuma="node", pi_apply_kuma="node")

    def execute(self, command, in_data, sudoable):
        self.assertFalse(sudoable)
        self.assertNotIn("mock-sensitive", command)
        self.assertIn("--context test -n uptime-kuma exec -i uptime-kuma-0 -c uptime-kuma --", command)
        if "sqlite3" in command:
            self.assertIn("-readonly", command)
            self.assertIn(b"PRAGMA query_only", in_data)
            self.assertNotRegex(in_data.decode(), r"(?i)\b(insert|update|delete|replace|drop)\b")
            return 0, json.dumps(self.raw).encode(), b""
        self.assertIn("node -e", command)
        self.writes.append(json.loads(in_data))
        self.raw = fixture()
        return 0, b'{"ok":true}', b""

    def action(self, mode, check=False):
        plugin = ActionModule.__new__(ActionModule)
        plugin._connection = SimpleNamespace(exec_command=self.execute, _shell=SimpleNamespace(tmpdir="unused"))
        plugin._task = SimpleNamespace(check_mode=check, args={"operation": mode}, async_val=0)
        result = plugin.run(task_vars=self.variables)
        self.assertNotIn("mock-sensitive", str(result))
        return result

    def test_private_export_and_no_overwrite(self):
        self.assertTrue(self.action("export", check=True)["changed"])
        self.assertFalse(self.path.exists())
        self.assertTrue(self.action("export")["changed"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(private_config(self.path, False, True, None), self.document)
        self.assertFalse(self.document["notifications"][0]["config"].get("applyExisting"))
        self.assertFalse(self.action("preview", check=True)["changed"])
        self.assertIn("never overwrites", self.action("export")["kuma_error"])
        self.assertEqual(self.writes, [])

    def test_missing_unsafe_or_invalid_document(self):
        self.assertTrue(self.action("preview", check=True)["failed"])
        self.path.symlink_to(self.path.parent / "missing")
        self.assertTrue(self.action("export")["failed"])
        self.path.unlink()
        self.path.write_text("version: 1\nversion: mock-sensitive\n")
        self.path.chmod(0o644)
        self.assertIn("0600", self.action("preview")["kuma_error"])
        self.path.chmod(0o600)
        self.assertIn("Duplicate", self.action("preview")["kuma_error"])
        self.path.write_text("config: [mock-sensitive")
        self.assertTrue(self.action("preview")["failed"])
        self.assertFalse(self.writes)

    def test_check_and_explicit_apply(self):
        self.action("export")
        self.raw["monitors"][0]["interval"] = 60
        self.raw["monitors"][0]["id"] = 83
        self.variables["kuma_plan"] = self.action("preview")
        self.assertFalse(self.variables["kuma_plan"]["saved_login"])
        self.assertFalse(self.variables["kuma_plan"]["otp_required"])
        self.assertEqual(self.variables["kuma_plan"]["summary"]["changes"], ["monitors[1] update interval"])
        self.assertTrue(self.action("apply", check=True)["changed"])
        self.assertFalse(self.writes)
        self.variables.update({key: dict(user_input="mock-sensitive") for key in ("kuma_user", "kuma_password", "kuma_otp")})
        self.assertTrue(self.action("apply")["changed"])
        self.assertEqual(self.writes[0]["login"], dict(username="mock-sensitive", password="mock-sensitive", token=""))
        self.assertFalse(self.login.exists())
        self.assertEqual(self.writes[0]["ids"]["monitors"]["Consumer"], 83)
        self.assertEqual(self.writes[0]["changes"]["monitors"], [self.document["monitors"][0]])
        self.assertFalse(self.action("preview", check=True)["changed"])
        self.assertEqual(len(self.writes), 1)

    def save_login(self):
        with patch.dict(self.variables, inventory_hostname="localhost",
                        kuma_user={"user_input": "operator"}, kuma_password={"user_input": "mock-sensitive"}):
            self.assertTrue(self.action("save_login")["changed"])

    def test_save_is_local_private_and_exclusive(self):
        self.assertTrue(self.action("save_login", check=True)["failed"])
        with patch.dict(self.variables, inventory_hostname="localhost"):
            self.assertTrue(self.action("save_login", check=True)["changed"])
            self.assertFalse(self.login.exists())
        self.save_login()
        self.assertEqual(stat.S_IMODE(self.login.stat().st_mode), 0o600)
        self.assertEqual(private_config(self.login, False, True, None),
                         dict(username="operator", password="mock-sensitive"))
        with patch.dict(self.variables, inventory_hostname="localhost",
                        kuma_user={"user_input": "other"}, kuma_password={"user_input": "different"}):
            self.assertIn("never overwrites", self.action("save_login")["kuma_error"])
        self.assertFalse(self.path.exists())
        self.assertFalse(self.writes)

    def test_saved_login_is_used_only_for_a_pending_apply(self):
        self.save_login()
        self.action("export")
        self.raw["monitors"][0]["interval"] = 60
        self.variables["kuma_plan"] = self.action("preview")
        self.assertTrue(self.variables["kuma_plan"]["saved_login"])
        self.assertFalse(self.variables["kuma_plan"]["otp_required"])
        self.assertTrue(self.action("apply")["changed"])
        self.assertEqual(self.writes[0]["login"], dict(username="operator", password="mock-sensitive", token=""))
        self.assertFalse(self.action("preview", check=True)["changed"])

    def test_saved_login_still_requires_a_live_second_factor(self):
        self.save_login()
        self.raw["otp_required"] = 1
        self.action("export")
        self.raw["monitors"][0]["interval"] = 60
        self.variables["kuma_plan"] = self.action("preview")
        self.assertTrue(self.variables["kuma_plan"]["otp_required"])
        self.assertIn("one-time", self.action("apply")["kuma_error"])
        self.assertFalse(self.writes)
        self.variables["kuma_otp"] = {"user_input": "001234"}
        self.assertTrue(self.action("apply")["changed"])
        self.assertEqual(self.writes[0]["login"]["token"], "001234")
        self.assertNotIn("001234", self.login.read_text())

    def test_bad_login_ignored_for_export_preview_and_no_change(self):
        self.login.write_text("invalid: [mock-sensitive")
        self.login.chmod(0o600)
        self.assertTrue(self.action("export")["changed"])
        self.assertFalse(self.action("preview")["pending"])
        self.assertFalse(self.action("apply")["changed"])
        self.raw["monitors"][0]["interval"] = 60
        self.assertTrue(self.action("preview", check=True)["pending"])
        self.assertTrue(self.action("apply", check=True)["pending"])
        self.variables["kuma_plan"] = self.action("preview")
        self.assertIn("uptime-kuma-login.yml", self.action("apply")["kuma_error"])
        self.assertFalse(self.writes)

    def test_reject_unsafe_and_invalid_login_without_fallback(self):
        self.action("export")
        self.raw["monitors"][0]["interval"] = 60
        self.login.symlink_to(self.path.parent / "missing")
        self.variables["kuma_plan"] = self.action("preview")
        self.assertTrue(self.variables["kuma_plan"]["saved_login"])
        self.assertTrue(self.action("apply")["failed"])
        self.login.unlink()
        self.login.hardlink_to(self.path)
        self.assertTrue(self.action("apply")["failed"])
        self.login.unlink()
        self.save_login()
        self.login.chmod(0o644)
        self.assertIn("0600", self.action("apply")["kuma_error"])
        self.login.chmod(0o600)
        for content in ("username: op", "username: op\npassword: 42", "username: op\npassword: ''",
                        "username: op\npassword: mock-sensitive\ntoken: forbidden",
                        "username: op\npassword: mock-sensitive\npassword: other"):
            self.login.write_text(content)
            self.assertTrue(self.action("apply")["failed"])
        self.assertFalse(self.writes)

    def test_partial_run_and_invalid_input_do_not_trigger_writes(self):
        self.action("export")
        self.raw["monitors"][0]["interval"] = 60
        self.variables["kuma_plan"] = self.action("preview", check=True)
        self.variables.update({key: dict(user_input="mock-sensitive") for key in ("kuma_user", "kuma_password", "kuma_otp")})
        self.raw["monitors"][1]["interval"] = 90
        self.assertIn("Plan changed", self.action("apply")["kuma_error"])
        self.variables["pi_apply_kuma"] = "another-host"
        self.assertTrue(self.action("apply")["failed"])
        self.raw["unsupported"] = 1
        self.assertTrue(self.action("preview")["failed"])
        self.assertFalse(self.writes)

    def test_empty_restore_and_manual_objects(self):
        empty = dict(version=1, notifications=[], monitors=[], pages=[])
        self.assertEqual({"version": 1, **plan(self.document, empty)[0]}, self.document)
        self.assertEqual(plan(empty, self.document)[1], [])
        extra = deepcopy(self.document)
        extra["pages"][0]["groups"][0]["monitors"].append(dict(name="Consumer", sendUrl=False, url=None))
        with self.assertRaises(Invalid):
            plan(self.document, extra)

    def test_ambiguity_and_missing_references(self):
        for update in (dict(parent="Missing"), dict(name="Jobs"), dict(notifications=["Missing"]),
                       dict(type="group"), dict(pushToken="changed"), dict(pushToken=""), dict(interval=0),
                       dict(active="false"), dict(unknown=True)):
            with self.subTest(update=update), self.assertRaises(Invalid):
                desired = deepcopy(self.document)
                desired["monitors"][0].update(update)
                plan(desired, self.document)
        for modify in ("duplicate", "circular", "page", "token"):
            with self.subTest(modify=modify), self.assertRaises(Invalid):
                desired = deepcopy(self.document)
                if modify == "duplicate":
                    desired["notifications"] *= 2
                elif modify == "circular":
                    desired["monitors"][1]["parent"] = "Jobs"
                elif modify == "page":
                    desired["pages"][0]["groups"][0]["monitors"][0]["name"] = "gone"
                else:
                    desired["monitors"].append(dict(desired["monitors"][0], name="Another"))
                plan(desired, self.document)


if __name__ == "__main__":
    unittest.main()
