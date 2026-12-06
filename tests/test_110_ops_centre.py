"""1.1.0 (Ops Centre S4): manifest, role, ``health --json``, ``keys --json``, the restricted Ops keys and modularity.

Scratch state and HOME only (conftest). Fixtures use placeholder names (host-a ...) and documentation addresses.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

import sshush
from sshush import cli, themes
from sshush.approvals import expected_confirmation
from sshush.backend import Backend
from sshush.mesh import fleet, meshplan
from sshush.mesh.common import write_json
from sshush.mesh.gate import approve, confirmation_for
from sshush.opscentre import contracts, health, keysmeta
from sshush.settings import OPS_HOSTS, Settings

ROOT = Path(__file__).resolve().parents[1]
OPS_CONFIRM = "APPROVE NEW KEYS ops-read,ops-act,ops-models"
# Planted secrets (synthetic). None of them may ever reach stdout, stderr or a payload.
PLANTED = {
    "api": "sk-proj-PLANTEDsecretVALUE0123456789abcd",
    "pem": "",  # 1.1.10 (f): a throwaway OpenSSH private key, made by ssh-keygen at test time (_planted_pem below)
    "url": "https://models.example.invalid/v1?key=PLANTEDurlKEY0123456789",
    "token": "ghp_PLANTEDtoken0123456789abcdefABCDEF",
}
PLANTED_MARKERS = ["PLANTED", "BEGIN OPENSSH"]  # 1.1.10 (f): the throwaway key's first body line is added at test time


def _run(argv: list[str], capsys) -> tuple[int, str, str]:
    try:
        rc = cli.main(argv)
    except SystemExit as exc:
        rc = int(exc.code or 0)
    out = capsys.readouterr()
    return rc, out.out, out.err


def _seeded(tmp_path: Path, this: str = "host-a") -> Backend:
    backend = Backend(tmp_path / "state", demo=False)
    payload, text = fleet.seed_plan(backend, this)
    approve(backend, payload, text, confirmation_for(payload))
    fleet.apply_seed(backend, payload)
    return backend


def _ops_keys(backend: Backend, capsys) -> None:
    rc, out, err = _run(["--state", str(backend.paths.root), "mesh", "ops-keys", "--confirm", OPS_CONFIRM], capsys)
    assert rc == 0, (out, err)


def ensure_planted_pem() -> None:
    """Fill PLANTED['pem'] in this process (needed under xdist: the module autouse fixture
    in this file does not run on workers that only collect other test modules)."""
    if PLANTED["pem"]:
        return
    import tempfile
    folder = Path(tempfile.mkdtemp(prefix="planted-key-"))
    key = folder / "planted"
    subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "planted", "-f", str(key)], check=True)
    pem = key.read_text().strip()
    assert pem.splitlines()[0].startswith("-" * 5 + "BEGIN OPENSSH") and len(pem.splitlines()) > 3
    PLANTED["pem"] = pem
    body = pem.splitlines()[1][:40]
    if body not in PLANTED_MARKERS:
        PLANTED_MARKERS.append(body)


def _no_planted(*texts: str) -> None:
    ensure_planted_pem()
    for text in texts:
        for marker in PLANTED_MARKERS:
            assert marker not in text
        for value in PLANTED.values():
            if value:
                assert value not in text


# ------------------------------------------------------------------ version -----
def test_version_is_110_everywhere():
    assert sshush.__version__ == "1.1.11" and sshush.STAGE == "1.1.11"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["version"] == "1.1.11"
    deps = project["dependencies"]
    assert "ops-core>=0.1.1,<0.2" in deps and "huddy-theme==0.2.0" in deps
    assert not [d for d in deps if re.match(r"(ops-agent|ops-collector|ops-tui|nuzehub)", d)]
    assert contracts.load_manifest().version == sshush.__version__


def test_version_command(capsys):
    assert _run(["--version"], capsys)[:2] == (0, "1.1.11\n")


# ------------------------------------------------------------ manifest/role -----
def test_manifest_and_role_validate_with_ops_core():
    from ops_core import manifest_errors, role_errors

    m = contracts.load_manifest()
    assert (m.schema, m.id, m.name, m.kind, m.audience) == ("ops-app/2", "sshush", "SSHush", "app", "david")
    assert m.hosts == ("airhub", "alphapro", "airclient") and m.uses_work_ssd is False and m.uses_models is False
    assert m.health_command == ("sshush", "health", "--json") and m.health_timeout_s == 2
    assert m.launch == {"airhub": "sshush", "alphapro": "sshush", "airclient": "sshush"} and m.provides == ("sshush",)
    assert manifest_errors(tomllib.loads(contracts.manifest_text()), sshush.__version__) == []
    role = contracts.load_role()
    assert role == {"schema": "ops-role/1", "id": "sshush", "app": "sshush", "class": "client",
                    "allowed_hosts": ["airhub", "alphapro", "airclient"], "requires": {"app_installed": True}}
    assert role_errors(tomllib.loads(contracts.role_text())) == []
    # The repo-root copies (shipped in the zip) are the packaged files.
    assert (ROOT / "ops-app.toml").read_text() == contracts.manifest_text()
    assert (ROOT / "ops-role.toml").read_text() == contracts.role_text()


@pytest.mark.parametrize("change", ["schema", "audience", "shell", "extra", "secret", "version", "work_ssd"])
def test_bad_manifests_are_rejected(change):
    from ops_core import manifest_errors

    data = copy.deepcopy(tomllib.loads(contracts.manifest_text()))
    if change == "schema":
        data["schema"] = "ops-app/9"
    elif change == "audience":
        data["audience"] = "everyone"
    elif change == "shell":
        data["health"]["command"] = "sshush health --json | cat"
    elif change == "extra":
        data["surprise"] = True
    elif change == "secret":
        data["name"] = PLANTED["api"]
    elif change == "version":
        data["version"] = "1.0.3"
    elif change == "work_ssd":
        data["uses_work_ssd"] = "yes"
    errors = manifest_errors(data, sshush.__version__)
    assert errors
    _no_planted(" ".join(errors))


@pytest.mark.parametrize("change", ["schema", "class", "extra", "host", "secret"])
def test_bad_roles_are_rejected(change):
    from ops_core import role_errors

    data = copy.deepcopy(tomllib.loads(contracts.role_text()))
    if change == "schema":
        data["schema"] = "ops-role/2"
    elif change == "class":
        data["class"] = "superuser"
    elif change == "extra":
        data["requires"]["root"] = True
    elif change == "host":
        data["allowed_hosts"] = ["somewhere"]
    elif change == "secret":
        data["id"] = PLANTED["token"]
    errors = role_errors(data)
    assert errors
    _no_planted(" ".join(errors))


# ------------------------------------------------------------------- health -----
def _health(state: Path, env_host: str | None = "botmachine", extra_env: dict[str, str] | None = None):
    env = {k: v for k, v in os.environ.items() if k != health.HOST_ENV}
    if env_host:
        env[health.HOST_ENV] = env_host
    env.update(extra_env or {})
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "sshush", "--state", str(state), "health", "--json"],
                          capture_output=True, text=True, env=env, timeout=10, check=False)
    return done, time.perf_counter() - started


def test_health_json_is_valid_ops_health(tmp_path):
    from ops_core import health_errors
    from ops_core.constants import HEALTH_MAX_BYTES

    done, _ = _health(tmp_path / "never-created")
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("\n") == 1 and done.stderr == ""
    payload = json.loads(done.stdout)
    assert health_errors(payload) == []
    assert len(done.stdout.encode()) < HEALTH_MAX_BYTES
    assert (payload["schema"], payload["app"], payload["version"], payload["host"]) == (
        "ops-health/1", "sshush", "1.1.11", "botmachine")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", payload["checked_at"])
    assert payload["theme"] == {"id": "huddy", "source": "huddy-theme 0.2.0"}
    assert set(payload["resources"]) == {"swap_used_mb", "swap_guard", "rss_mb"}
    assert all(isinstance(v, (bool, int)) for v in payload["counters"].values())
    assert {"hosts_total", "hosts_reachable", "keys_ok"} <= set(payload["counters"])
    assert "last_sync_age_s" not in payload["counters"]  # never synced: omitted, not invented
    assert len(payload["summary"]) <= 80 and not re.search(r"[/\\~\n]", payload["summary"])
    assert not (tmp_path / "never-created").exists(), "health writes nothing"


def test_health_latency_budget(tmp_path):
    backend = _seeded(tmp_path)
    times = []
    for _ in range(10):
        done, took = _health(backend.paths.root)
        assert done.returncode == 0, done.stderr
        times.append(took)
    assert statistics.median(times) < 1.0, times
    assert max(times) < 2.0, times


def test_health_counters_from_local_state(tmp_path, capsys):
    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    _ops_keys(backend, capsys)
    sync_runs = backend.paths.root / "sync-runs"
    sync_runs.mkdir(mode=0o700)
    write_json(sync_runs / "run-one.json", {"at": "2026-01-01T00:00:00+00:00"})
    c = health.counters(backend.paths.root)
    assert c["hosts_total"] == len(backend.inventory.list_devices()) > 0
    assert c["hosts_reachable"] == 0 and c["keys_ok"] is True and c["ops_keys_ok"] is True
    assert isinstance(c["last_sync_age_s"], int) and c["last_sync_age_s"] > 0
    payload, valid = health.checked(health.build(backend.paths.root, "botmachine"), "botmachine")
    assert valid and payload["status"] == "ok"


def test_health_host_resolution(tmp_path):
    from ops_core import HOSTS

    assert OPS_HOSTS == HOSTS
    state = tmp_path / "state"
    state.mkdir()
    # Nothing set: no JSON, a short reason without a hostname or path, non-zero exit.
    done, _ = _health(state, env_host=None)
    assert done.returncode == health.EXIT_NO_HOST and done.stdout == ""
    assert str(tmp_path) not in done.stderr and os.uname().nodename not in done.stderr
    # An unknown id in the environment is not used either.
    done, _ = _health(state, env_host="not-a-host")
    assert done.returncode == health.EXIT_NO_HOST and done.stdout == ""
    # Environment (tests) ...
    assert json.loads(_health(state, env_host="botmachine")[0].stdout)["host"] == "botmachine"
    # ... is overridden by the settings key ops_host ...
    Settings(state / "settings.json").save({"ops_host": "alphapro"})
    assert json.loads(_health(state, env_host="botmachine")[0].stdout)["host"] == "alphapro"
    # ... which is overridden by the fleet's this when that is an Ops host id.
    write_json(state / "mesh.json", {"version": 1, "this": "airclient", "devices": {}})
    assert json.loads(_health(state, env_host="botmachine")[0].stdout)["host"] == "airclient"
    # A placeholder fleet name (not an Ops id) falls through to the settings key.
    write_json(state / "mesh.json", {"version": 1, "this": "host-a", "devices": {}})
    assert json.loads(_health(state, env_host=None)[0].stdout)["host"] == "alphapro"


def test_settings_ops_host_is_optional_and_validated(tmp_path):
    path = tmp_path / "settings.json"
    s = Settings(path)
    assert "ops_host" not in s.load()
    s.save({"theme": "github-dark"})
    assert "ops_host" not in json.loads(path.read_text())
    s.save({"ops_host": "Somewhere-Else"})
    assert "ops_host" not in json.loads(path.read_text())
    s.save({"ops_host": "AirHub"})
    assert s.load()["ops_host"] == "airhub" and s.load()["theme"] == "github-dark"


def test_health_planted_secrets_never_appear(tmp_path, capsys):
    backend = _seeded(tmp_path)
    root = backend.paths.root
    settings = json.loads((root / "settings.json").read_text()) if (root / "settings.json").exists() else {}
    settings.update({"theme": PLANTED["api"], "note": PLANTED["pem"], "ops_host": PLANTED["token"]})
    (root / "settings.json").write_text(json.dumps(settings))
    backend.add_device(display="Host-Z", origin_value="remote", user="you", notes=PLANTED["url"],
                       endpoints=[{"host": "192.0.2.77", "port": 22, "family_preference": "ipv4",
                                   "interface_preference": ""}])
    (root / "sync-runs").mkdir(mode=0o700)
    write_json(root / "sync-runs" / "run-x.json", {"at": PLANTED["token"], "remote_path": PLANTED["url"]})
    done, _ = _health(root, extra_env={"OPENAI_API_KEY": PLANTED["api"], "GH_TOKEN": PLANTED["token"]})
    assert done.returncode == 0, done.stderr
    _no_planted(done.stdout, done.stderr)
    assert json.loads(done.stdout)["theme"]["id"] == "huddy"


@pytest.mark.parametrize("field", ["summary", "check"])
@pytest.mark.parametrize("kind", sorted(PLANTED))
def test_health_payload_with_a_secret_becomes_invalid_health(tmp_path, field, kind):
    payload = health.build(tmp_path / "none", "botmachine")
    secret = PLANTED[kind].replace("\n", " ").replace("/", " ")
    if field == "summary":
        payload["summary"] = secret[:80]
    else:
        payload["checks"][0]["detail"] = secret[:80]
    out, valid = health.checked(payload, "botmachine")
    assert not valid and out["summary"] == "invalid-health" and out["status"] == "unknown"
    assert out["host"] == "botmachine" and out["app"] == "sshush" and out["version"] == "1.1.11"
    _no_planted(json.dumps(out))


# --------------------------------------------------------------------- keys -----
def test_keys_json_is_metadata_only(tmp_path, capsys):
    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    _ops_keys(backend, capsys)
    backend.generate_key("gh-main", PLANTED["api"], passphrase=None, confirm_empty=True)  # planted comment
    rows = backend.inventory.list_user_keys()
    with sqlite3.connect(backend.paths.inventory_db) as conn:  # a planted private block where public text lives
        conn.execute("UPDATE user_keys SET public_text = ? WHERE purpose = 'gh-main'",
                     ("ssh-ed25519 AAAAPLANTED " + PLANTED["pem"],))
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "--json"], capsys)
    assert rc == 0, err
    doc = json.loads(out)
    assert (doc["schema"], doc["app"], doc["version"]) == ("sshush-keys/1", "sshush", "1.1.11")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", doc["checked_at"])
    assert [k["purpose"] for k in doc["keys"]] == [r["purpose"] for r in rows]
    assert {"ops-read", "ops-act", "ops-models", "mesh-admin", "mesh-sync", "mesh-tasks", "gh-main"} == {
        k["purpose"] for k in doc["keys"]}
    for item in doc["keys"]:
        assert tuple(item) == keysmeta.FIELDS
        assert item["type"] == "ed25519" and item["fingerprint"].startswith("SHA256:")
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", item["created_at"])
        assert item["created_at"][-6:] in {"-05:00", "-04:00"}  # shown in ET
        assert item["has_passphrase"] is False and item["retired"] is False
        assert item["installed_on"] == [] and isinstance(item["age_s"], int) and item["rekey_pending"] is False
    gh = next(k for k in doc["keys"] if k["purpose"] == "gh-main")
    assert gh["comment"].startswith("[redacted:")
    for row in rows:  # no private path, public text or key blob of any key
        assert str(row["private_path"]) not in out
        assert str(row["public_text"]).split()[1] not in out
    for bad in ("private_path", "public_text", "PRIVATE KEY", "ssh-ed25519", "AAAAC3Nz"):
        assert bad not in out
    _no_planted(out, err)


def test_keys_json_refuses_when_a_secret_survives(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    import ops_core

    monkeypatch.setattr(ops_core, "scrub_obj", lambda obj: (obj, None))
    monkeypatch.setattr(keysmeta, "_type", lambda _t: PLANTED["token"])
    backend.generate_key("gh-main", "plain-comment", passphrase=None, confirm_empty=True)
    with pytest.raises(keysmeta.KeysRefused):
        keysmeta.keys_payload(backend)


def test_keys_list_and_generate_unchanged(tmp_path, capsys):
    state = tmp_path / "state"
    rc, out, err = _run(["--state", str(state), "keys", "generate", "--purpose", "gh-main", "--comment", "c-one",
                         "--no-passphrase"], capsys)
    assert rc == 0 and out.startswith("generated ") and "SHA256:" in out, err
    rc, out, _ = _run(["--state", str(state), "--plain", "keys", "list"], capsys)
    rows = json.loads(out)
    assert rc == 0 and len(rows) == 1 and "private_path" not in rows[0] and rows[0]["public_text"].startswith("ssh-ed25519 ")
    rc, _out, err = _run(["--state", str(state), "keys"], capsys)
    assert rc == 2 and "--json" in err


def test_typed_approvals_unchanged():
    assert expected_confirmation({"action": "key.create", "purposes": ["ops-read", "ops-act", "ops-models"]}) == OPS_CONFIRM
    assert expected_confirmation({"action": "key.create", "purposes": list(meshplan.PURPOSES)}) == (
        "APPROVE NEW KEYS mesh-admin,mesh-sync,mesh-tasks")
    assert expected_confirmation({"action": "key.rekey", "purpose": "mesh-sync"}) == "APPROVE REKEY mesh-sync"
    assert expected_confirmation({"action": "key.retire", "fingerprint": "SHA256:abc"}) == "APPROVE RETIRE SHA256:abc"
    assert expected_confirmation({"action": "key.rekey_undo", "rekey_id": "rk_0123"}) == "APPROVE UNDO REKEY rk_0123"


# ----------------------------------------------------------------- Ops keys -----
def test_ops_keys_preview_typed_approval_and_files(tmp_path, capsys):
    assert importlib.util.find_spec("ops_agent") is None, "standalone: ops-agent is not installed here"
    backend = _seeded(tmp_path)
    state = str(backend.paths.root)
    rc, out, _ = _run(["--state", state, "mesh", "ops-keys"], capsys)  # not a TTY: preview only
    assert rc == 3 and f'--confirm "{OPS_CONFIRM}"' in out and "ops-agent read-only" in out
    assert meshplan.missing_ops_purposes(backend) == list(meshplan.OPS_PURPOSES)
    rc, out, err = _run(["--state", state, "mesh", "ops-keys", "--confirm", "APPROVE NEW KEYS ops-read"], capsys)
    assert rc != 0 and meshplan.missing_ops_purposes(backend) == list(meshplan.OPS_PURPOSES)
    rc, out, err = _run(["--state", state, "mesh", "ops-keys", "--confirm", OPS_CONFIRM], capsys)
    assert rc == 0 and out.count("passphrase=no") == 3, (out, err)
    assert meshplan.missing_ops_purposes(backend) == [] and meshplan.missing_purposes(backend) == list(meshplan.PURPOSES)
    for purpose in meshplan.OPS_PURPOSES:
        key = meshplan.active_key(backend, purpose)
        assert key is not None and not key["has_passphrase"] and key["comment"] == f"sshush-host-a-{purpose}"
        private = Path(str(key["private_path"]))
        assert private.stat().st_mode & 0o777 == 0o600 and private.parent.stat().st_mode & 0o777 == 0o700
    rc, out, _ = _run(["--state", state, "mesh", "ops-keys", "--confirm", OPS_CONFIRM], capsys)
    assert rc == 0 and "already exist" in out


def test_ops_authorized_keys_lines_and_validator(tmp_path, capsys):
    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    dest_home = str((tmp_path / "dest-home").resolve())
    Path(dest_home).mkdir(mode=0o700, exist_ok=True)
    before = meshplan.block_lines(backend, "host-a")
    _ops_keys(backend, capsys)
    lines = meshplan.block_lines(backend, "host-a", dest_home=dest_home)
    assert lines[:3] == before  # mesh lines unchanged
    by_tag = {line.split()[-1].split(":")[-1]: line for line in lines}
    from sshush.mesh.opsagent import ops_agent_option
    assert by_tag["ops-read"].startswith(ops_agent_option(dest_home, "read-only") + " ssh-ed25519 ")
    assert by_tag["ops-act"].startswith(ops_agent_option(dest_home, "act-gate") + " ssh-ed25519 ")
    assert by_tag["ops-models"].startswith('restrict,port-forwarding,permitopen="127.0.0.1:11434",'
                                           'permitopen="127.0.0.1:1234",command="/usr/bin/false" ssh-ed25519 ')
    blob = "A" * 68
    bad = [
        f"ssh-ed25519 {blob} sshush:host-a:ops-read",  # an Ops key without its restrictions
        f"restrict ssh-ed25519 {blob} sshush:host-a:ops-act",
        f'restrict,command="ops-agent read-only" ssh-ed25519 {blob} sshush:host-a:ops-act',  # wrong purpose
        f'restrict,command="ops-agent read-only" ssh-ed25519 {blob} sshush:host-a:mesh-admin',
        f'restrict,command="/bin/sh" ssh-ed25519 {blob} sshush:host-a:ops-read',
        f'restrict,port-forwarding ssh-ed25519 {blob} sshush:host-a:ops-models',
        f'restrict,port-forwarding,permitopen="127.0.0.1:22",command="/usr/bin/false" ssh-ed25519 {blob} sshush:host-a:ops-models',
        "ssh-ed25519 AAAA; rm -rf / sshush:a:b",
    ]
    for line in lines:
        assert meshplan._AK_LINE.fullmatch(line), line
    for line in bad:
        assert not meshplan._AK_LINE.fullmatch(line), line
    # The remote script (POSIX sh + grep -E) accepts exactly the same lines.
    ak = tmp_path / "remote" / "authorized_keys"
    ak.parent.mkdir()
    ak.write_text("ssh-ed25519 " + "C" * 68 + " bot@box\n")

    def script(rows: list[str]) -> subprocess.CompletedProcess[str]:
        data = "MODE install\nSOURCE host-a\n" + "".join(r + "\n" for r in rows) + "END\n"
        return subprocess.run(["/bin/sh", "-c", meshplan.REMOTE_BLOCK_SCRIPT], input=data, text=True, capture_output=True,
                              env=dict(os.environ, SSHUSH_AK_FILE=str(ak)), check=False)

    done = script(lines)
    assert done.returncode == 0 and done.stdout.startswith("changed "), done.stderr
    assert ak.read_text().endswith("".join(x + "\n" for x in lines) + "# <<< sshush:host-a <<<\n")
    installed = ak.read_text()
    for line in bad:
        refused = script([line])
        assert refused.returncode == 2 and "bad key line" in refused.stderr and ak.read_text() == installed, line


def test_fragment_ops_stanzas(tmp_path, capsys):
    from tests.test_060_mesh import _fake_pin

    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    _fake_pin(backend, "host-b")
    before = meshplan.render_fragment(backend)
    assert "-ops-" not in before
    _ops_keys(backend, capsys)
    text = meshplan.render_fragment(backend)
    assert text.startswith(before.rsplit("\n", 1)[0][:200])
    blocks = {b.split("\n", 1)[0][5:]: b for b in text.split("\n\n") if b.startswith("Host ")}
    for name in ("host-b", "host-b-tb"):
        mesh_block = blocks[name]
        assert "ConnectTimeout 8" in mesh_block and "IdentitiesOnly yes" in mesh_block
        assert "BatchMode" not in mesh_block  # mesh stanzas unchanged
        for purpose in meshplan.OPS_PURPOSES:
            b = blocks[f"{name}-{purpose}"]
            key = meshplan.active_key(backend, purpose)
            assert key is not None
            for want in ("IdentitiesOnly yes", "IdentityAgent none", "BatchMode yes", "ForwardAgent no",
                         "ConnectTimeout 3", "StrictHostKeyChecking yes", f"IdentityFile {key['private_path']}"):
                assert f"  {want}" in b, (purpose, want)
            assert b.count("IdentityFile") == 1
    assert not (Path(os.environ["HOME"]) / ".ssh").exists()


# --------------------------------------------------------------- modularity -----
def test_ops_core_and_huddy_theme_import_starts_nothing():
    code = ("import threading, sys; before = threading.active_count(); import ops_core, huddy_theme; "
            "import sshush.opscentre.health, sshush.opscentre.keysmeta, sshush.opscentre.contracts; "
            "print(threading.active_count() - before, "
            "sorted(m for m in sys.modules if m.split('.')[0] in {'ops_agent', 'ops_collector', 'ops_tui', 'nuzehub_tui'}))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=30)
    assert done.stdout.strip() == "0 []", done.stdout
    assert threading.active_count() >= 1


def test_source_never_imports_other_ops_packages():
    pattern = re.compile(r"^\s*(from|import)\s+(ops_agent|ops_collector|ops_tui|nuzehub_tui)\b", re.M)
    files = list(Path(sshush.__file__).parent.rglob("*.py"))  # the package under test (wheel or source)
    assert len(files) > 50
    for path in files:
        assert not pattern.search(path.read_text(encoding="utf-8")), path


def test_no_ops_state_needed_or_created(tmp_path, capsys):
    home = Path(os.environ["HOME"])
    backend = _seeded(tmp_path)
    _ops_keys(backend, capsys)
    _health(backend.paths.root)
    _run(["--state", str(backend.paths.root), "keys", "--json"], capsys)
    for rel in (".config/ops-centre", "Library/Caches/ops-centre", "Library/Application Support/ops-centre",
                ".local/share/ops-centre", "shared.json"):
        assert not (home / rel).exists(), rel


# -------------------------------------------------------------- huddy-theme -----
def test_huddy_theme_is_the_token_source():
    import huddy_theme

    for tid in ("huddy", "github-dark"):
        mine, theirs = themes.BY_ID[tid], huddy_theme.BY_ID[tid]
        variant = themes.SSHUSH_VARIANT[tid]
        for name in themes._PALETTE_FIELDS:
            want = variant.get(name, getattr(theirs, name))
            got = getattr(mine, name)
            assert (tuple(got) if name == "branches" else got) == (tuple(want) if name == "branches" else want), name
    # Only these documented roles differ from huddy-theme (SSHush 1.0.3's own variant; the look is unchanged).
    assert set(themes.SSHUSH_VARIANT["huddy"]) == {"panel", "foreground", "muted", "secondary", "success", "warning",
                                                  "error", "branches"}
    assert set(themes.SSHUSH_VARIANT["github-dark"]) == {"panel"}
    assert themes.BY_ID["huddy"].background == huddy_theme.HUDDY.background == "#080e19"
    assert themes.resolve("gods-eye-hud") == "huddy" and themes.DEFAULT == huddy_theme.DEFAULT


def test_tui_ops_keys_action_matches_the_cli(tmp_path):
    from sshush.errors import SSHushError
    from sshush.ui import tools06

    backend = _seeded(tmp_path)
    assert tools06.PARITY["mesh ops-keys"] == ("MeshScreen", "ops-keys")
    plan = tools06._ops_keys(backend, {})
    assert plan.confirmation == "APPROVE NEW KEYS ops-read,ops-act,ops-models"
    assert "ops-agent read-only" in plan.text and "127.0.0.1:1234" in plan.text
    with pytest.raises(SSHushError):
        plan.run("APPROVE NEW KEYS ops-read", None)  # a wrong line is refused, nothing is created
    assert meshplan.missing_ops_purposes(backend) == list(meshplan.OPS_PURPOSES)
    out = plan.run(plan.confirmation, None)
    assert out.count("passphrase=no") == 3
    assert meshplan.missing_ops_purposes(backend) == []
    assert tools06._ops_keys(backend, {}).blocked


@pytest.fixture(autouse=True, scope="module")
def _planted_pem(tmp_path_factory):
    """1.1.11 (f): the planted private key is generated for this run (ssh-keygen, no passphrase, thrown away)."""
    ensure_planted_pem()
    yield
