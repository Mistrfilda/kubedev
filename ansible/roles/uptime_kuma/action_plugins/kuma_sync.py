"""Keep the Kuma document on the controller, outside Ansible's variables and logs."""

import json
import os
from pathlib import Path
import re
import shlex
import stat

from ansible import constants as C
from ansible.plugins.action import ActionBase
import yaml


FILES = Path(__file__).resolve().parents[1] / "files"
LOGIN_FILE = "uptime-kuma-login.yml"
SECTIONS = ("notifications", "monitors", "pages")
COMMON = set("name type parent active description weight interval retryInterval maxretries "
             "resendInterval timeout upsideDown conditions notifications".split())
OPTIONS = {
    "group": set(),
    "push": {"pushToken"},
    "port": {"hostname", "port", "ipFamily"},
    "mysql": {"databaseConnectionString", "databaseQuery"},
    "http": set("url method body headers httpBodyEncoding authMethod basic_auth_user basic_auth_pass "
                "accepted_statuscodes ipFamily maxredirects ignoreTls cacheBust expiryNotification "
                "domainExpiryNotification saveResponse saveErrorResponse responseMaxLength "
                "retryOnlyOnStatusCodeFailure".split()),
}
PAGE = set("slug title description icon theme autoRefreshInterval showTags customCSS footerText "
           "showPoweredBy rssTitle analyticsId analyticsScriptUrl analyticsType showCertificateExpiry "
           "showOnlyLastHeartbeat domainNameList groups".split())
FLAGS = set("active upsideDown ignoreTls cacheBust expiryNotification domainExpiryNotification "
            "saveResponse saveErrorResponse retryOnlyOnStatusCodeFailure showTags showPoweredBy "
            "showCertificateExpiry showOnlyLastHeartbeat".split())


class Invalid(Exception):
    """Only fixed messages, field names and list positions may be reported."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        require(len(result) == len(node.value), "Duplicate YAML key.")
        return result


def private_config(path, export, preview, document):
    folder = path.parent
    if export and not os.path.lexists(folder):
        if preview:
            return document
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(folder.is_dir() and not folder.is_symlink() and folder.stat().st_uid == os.getuid()
            and stat.S_IMODE(folder.stat().st_mode) == 0o700, "Use a private ~/.config/kubedev directory (0700).")
    if export:
        require(not os.path.lexists(path), "Private Kuma file already exists. This operation never overwrites it.")
        if not preview:
            data = yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=120)
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(data)
        return document
    require(path.is_file() and not path.is_symlink(), f"Expected a regular private {path.name} in ~/.config/kubedev.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1,
                "The private file must be owned by you, unlinked from other files and mode 0600.")
        document = yaml.load(stream, Loader=UniqueLoader)
        # Reject non-JSON values (including accidental YAML dates) during preview.
        json.dumps(document, allow_nan=False)
        return document


def validate_login(login):
    require(isinstance(login, dict) and set(login) == {"username", "password"}
            and all(isinstance(value, str) and value.strip() for value in login.values()),
            "The Kuma login must contain only a non-empty username and password as strings.")
    return login


def interactive_login(task_vars):
    # Strip Ansible's string tags before serializing the local YAML.
    return validate_login({key: str(task_vars[var].get("user_input") or "") for key, var in (
        ("username", "kuma_user"), ("password", "kuma_password"))})


def apply_login(path, task_vars, otp_required):
    if task_vars["kuma_plan"]["saved_login"]:
        try:
            login = validate_login(private_config(path, False, False, None))
        except Invalid:
            raise
        except Exception:
            raise Invalid("Cannot read uptime-kuma-login.yml. Check the private YAML.") from None
    else:
        login = interactive_login(task_vars)
    token = task_vars.get("kuma_otp", {}).get("user_input") if otp_required else ""
    require(not otp_required or (isinstance(token, str) and token.strip()), "Enter the current Kuma one-time code.")
    return {**login, "token": token}


def index(items, key="name"):
    require(isinstance(items, list), "Expected a list in the Kuma document.")
    result = {}
    for item in items:
        name = item.get(key)
        require(isinstance(name, str) and name.strip() and name not in result,
                "Missing or duplicate name or slug. Resolve ambiguous objects before continuing.")
        result[name] = item
    return result


def normalize(raw):
    require(not raw["unsupported"], "Unsupported Kuma settings. Check the SQLite prerequisites in docs/uptime-kuma.md.")
    ids = {s: {} for s in SECTIONS}
    # getMonitor.active also reflects paused ancestors. Keep the independent switch.
    ids["active"] = {m["name"]: bool(m["active"]) for m in raw["monitors"]}
    for section in SECTIONS:
        for item in raw[section]:
            if section == "pages":
                ids[section][item["slug"]] = {g["name"]: g.pop("id") for g in item["groups"]}
                for group in item["groups"]:
                    for link in group["monitors"]:
                        link["sendUrl"] = bool(link["sendUrl"])
            else:
                ids[section][item["name"]] = item.pop("id")
            if section == "notifications":
                item["isDefault"] = bool(item["isDefault"])
                for key in ("id", "name", "isDefault", "applyExisting"):
                    item["config"].pop(key, None)
            if section == "monitors":
                item.update(item.pop("options"))
            for key in FLAGS.intersection(item):
                item[key] = bool(item[key])
    return {"version": 1, **{s: raw[s] for s in SECTIONS}}, ids


def validate_monitor(row, current, tokens, where):
    kind = row.get("type")
    require(kind in OPTIONS and row.keys() <= COMMON | OPTIONS[kind], where + "unsupported type or field.")
    require(not current or current["type"] == kind, where + "refusing to change monitor type.")
    require(not current or "weight" not in row or row["weight"] == current["weight"],
            where + "weight is set on creation only.")
    for key in ("interval", "retryInterval", "resendInterval", "maxretries"):
        minimum = 1 if key in ("interval", "retryInterval") else 0
        value = row.get(key, 0)
        require(type(value) is int and value >= minimum, where + "invalid interval or retry setting.")
    require("parent" in row and "active" in row and isinstance(row.get("notifications"), list)
            and all(type(row[key]) is bool for key in FLAGS.intersection(row)),
            where + "set parent, boolean flags and notifications explicitly.")
    require(isinstance(row.get("conditions", []), list), where + "invalid conditions.")
    if kind == "push":
        token = row.get("pushToken")
        require(isinstance(token, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", token)
                and tokens.setdefault(token, row["name"]) == row["name"],
                where + "missing or reused push token.")
        require(not current or token == current["pushToken"], where + "refusing to rotate a push token.")
    elif kind == "http":
        require(isinstance(row.get("url"), str) and row["url"].startswith(("https://", "http://"))
                and row.get("authMethod") in (None, "", "none", "basic"),
                where + "missing URL or unsupported authentication.")
        if row.get("authMethod") == "basic":
            require(row.get("basic_auth_user") and row.get("basic_auth_pass"), where + "missing HTTP credentials.")
    elif kind == "port":
        require(row.get("hostname") and type(row.get("port")) is int and 0 < row["port"] <= 65535,
                where + "invalid TCP target.")
    elif kind == "mysql":
        require(row.get("databaseConnectionString"), where + "missing database target.")


def plan(desired, live):
    require(set(desired) == {"version", *SECTIONS} and desired["version"] == 1,
            "Expected version 1 with notifications, monitors and pages.")
    existing = {s: index(live[s], "slug" if s == "pages" else "name") for s in SECTIONS}
    wanted = {s: index(desired[s], "slug" if s == "pages" else "name") for s in SECTIONS}
    monitors = {**existing["monitors"], **wanted["monitors"]}
    tokens = {}
    for row in live["monitors"]:
        if row["type"] == "push":
            require(tokens.setdefault(row["pushToken"], row["name"]) == row["name"], "Duplicate live push token.")
    changes = {s: [] for s in SECTIONS}
    summary = []
    for section in SECTIONS:
        for i, (name, row) in enumerate(wanted[section].items(), 1):
            where = f"{section}[{i}] "
            old = existing[section].get(name)
            if section == "notifications":
                require(set(row) == {"name", "config", "isDefault"} and type(row["isDefault"]) is bool
                        and row["config"].get("type") == "discord"
                        and not {"applyExisting", "id", "isDefault", "name"}.intersection(row["config"])
                        and (not old or old["config"]["type"] == "discord"), where + "expected Discord configuration.")
            elif section == "monitors":
                validate_monitor(row, old, tokens, where)
                refs = row["notifications"]
                require(set(refs) <= (existing["notifications"].keys() | wanted["notifications"].keys())
                        and len(set(refs)) == len(refs), where + "check notification references.")
                row["notifications"] = sorted(refs)
                seen = {name}
                parent = row.get("parent")
                while parent is not None:
                    require(parent not in seen and monitors.get(parent, {}).get("type") == "group",
                            where + "missing, invalid or circular parent.")
                    seen.add(parent)
                    parent = monitors[parent].get("parent")
            else:
                require(set(row) == PAGE and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
                        and row["title"] and all(type(row[k]) is bool for k in FLAGS.intersection(row))
                        and isinstance(row["icon"], str) and not row["icon"].startswith(("data:", "/upload/")),
                        where + "invalid page.")
                groups = index(row["groups"])
                for group in groups.values():
                    require(set(group) == {"name", "monitors"} and index(group["monitors"]).keys() <= monitors.keys()
                            and all(set(link) == {"name", "sendUrl", "url"} and type(link["sendUrl"]) is bool
                                    for link in group["monitors"]),
                            where + "invalid group or monitor link.")
                # Kuma replaces the entire public group list on save.
                for group in index((old or {}).get("groups", [])).values():
                    target = groups.get(group["name"])
                    require(target and index(group["monitors"]).keys() <= index(target["monitors"]).keys(),
                            where + "refusing to remove public groups or links.")
                require(row["domainNameList"] == (old or {}).get("domainNameList", []),
                        where + "configure custom domains separately.")
            fields = sorted(k for k in row if not old or row[k] != old.get(k))
            if fields:
                summary.append(where + ("update " + ", ".join(fields) if old else "create"))
                changes[section].append(row)
    return changes, summary


class ActionModule(ActionBase):
    """Pass sensitive data over the current SSH channel, never as command arguments."""

    _supports_check_mode = True

    def execute(self, context, args, data):
        command = shlex.join(["/snap/bin/microk8s", "kubectl", "--context", context, "-n", "uptime-kuma",
                              "exec", "-i", "uptime-kuma-0", "-c", "uptime-kuma", "--", *args])
        rc, output, _ = self._connection.exec_command(command, in_data=data, sudoable=False)
        require(rc == 0, "Kuma command failed. Check the pod and version, then preview again before retrying.")
        return json.loads(output)

    def snapshot(self, context):
        raw = self.execute(context, ["sqlite3", "-batch", "-bail", "-init", "/dev/null", "-readonly",
                                     "/app/data/kuma.db"], (FILES / "snapshot.sql").read_bytes())
        return (*normalize(raw), bool(raw["otp_required"]))

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        try:
            require(not C.DEFAULT_DEBUG, "Disable Ansible debug logging before running this play.")
            op = self._task.args["operation"]
            target = task_vars["inventory_hostname"]
            preview = self._task.check_mode
            directory = Path.home() / ".config/kubedev"
            login_path = directory / LOGIN_FILE
            if op == "save_login":
                require(target == "localhost", "Save the Kuma login on localhost only.")
                private_config(login_path, True, preview, None if preview else interactive_login(task_vars))
                result.update(changed=True)
                return result
            require(op in ("preview", "export", "apply") and task_vars["kuma_pod"]["rc"] == 0,
                    "Run the complete Kuma playbook.")
            export = op == "export"
            if export or op == "apply":
                require(task_vars.get(f"pi_{op}_kuma") == target, "Specify the exact primary alias.")
            context = task_vars["k8s_context"]
            live, ids, otp_required = self.snapshot(context)
            path = directory / "uptime-kuma.yml"
            if export:
                plan(live, live)
            desired = private_config(path, export, preview, live)
            changes, details = plan(desired, live)
            counts = {s: len(desired[s]) for s in SECTIONS}
            summary = {"objects": counts, "changes": ["export private YAML"] if export else details}
            if op == "preview" and not preview and details and task_vars.get("pi_apply_kuma") == target:
                # Only expose prompt decisions. Read the file after the apply guard below.
                result.update(saved_login=os.path.lexists(login_path), otp_required=otp_required)
            if op == "apply" and not preview and details:
                require(task_vars["kuma_plan"]["summary"] == summary, "Plan changed. Preview again.")
                login = apply_login(login_path, task_vars, otp_required)
                data = json.dumps({"login": login, "changes": changes, "ids": ids}).encode()
                reply = self.execute(context, ["node", "-e", (FILES / "apply.js").read_text()], data)
                require(reply.get("ok"), "Kuma rejected an operation. Check login and run --check for remaining changes.")
                remaining = plan(desired, self.snapshot(context)[0])[1]
                require(not remaining, "Changes did not converge. Preview again before retrying.")
            result.update(changed=export or (bool(details) and (preview or op == "apply")),
                          pending=bool(details), summary=summary)
        except Invalid as exc:
            result.update(failed=True, kuma_error=str(exc))
        except Exception:
            # SQLite, SSH, JSON and YAML exceptions can include private data.
            result.update(failed=True, kuma_error="Check Kuma connectivity, private YAML and schema. Details withheld.")
        return result
