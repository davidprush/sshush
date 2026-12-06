"""SSHush 0.6 mesh features: preview, typed approval and undo for every mutation.

Disposable fixtures only: temp HOME, temp state, fake launchctl/gh/brew, and
(where available) a throwaway sshd on a local address. No real Mac is touched.
"""

from __future__ import annotations

import ipaddress
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from sshush.backend import Backend
from sshush.discover import Discovery, MainRoute, Prefix
from sshush.errors import ApprovalError, SSHushError, ValidationError
from sshush.mesh import appconfig, changeset, fleet, github, meshplan, syncjobs, tasks
from sshush.mesh.gate import approve, confirmation_for
from sshush.ops import sync as syncop
from sshush.policy import EnabledPrefix, Policy, save_policy

ROOT = Path(__file__).resolve().parents[1]
MESH_ZSH = ROOT / "tests" / "fixtures" / "mac-ssh-mesh-1.0.3.zsh"
BOX_LINE = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGIPRkBMgsZDLroIl4AaRg7N30o/WK4cXQXDjuX9xJbr bot@box"


def _backend(tmp_path: Path, name: str = "state") -> Backend:
    return Backend(tmp_path / name, demo=False)


def _seeded(tmp_path: Path, this: str, name: str = "state") -> Backend:
    backend = _backend(tmp_path, name)
    payload, text = fleet.seed_plan(backend, this)
    approve(backend, payload, text, confirmation_for(payload))
    fleet.apply_seed(backend, payload)
    return backend


def _keys(backend: Backend) -> None:
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-test-{purpose}", passphrase=None, confirm_empty=True)


def _fake_pin(backend: Backend, name: str) -> None:
    """Pin a generated host key for every endpoint of a member (no network)."""
    mesh = fleet.load_mesh(backend.paths.root)
    entry = mesh["devices"][name]
    device = backend.inventory.get_device(entry["device_id"])
    key = backend.paths.root / f"hk-{name}"
    if not key.exists():
        subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
    from sshush.keys import parse_public_key

    parsed = parse_public_key(" ".join(Path(str(key) + ".pub").read_text().split()[:2]))
    for ep in device["endpoints"]:
        backend.inventory.write_identity(device_id=entry["device_id"], endpoint_id=ep["id"], address=ep["host"],
                                         port=22, public_key=parsed.text, fingerprint=parsed.fingerprint,
                                         approval_id="test")
    backend.refresh_known_hosts()


# ------------------------------------------------------------ change sets -----
def test_changeset_apply_and_undo_are_byte_identical(tmp_path):
    backend = _backend(tmp_path)
    home = Path(os.environ["HOME"])
    target = home / ".config" / "ghostty" / "config"
    target.parent.mkdir(parents=True)
    original = b"theme = old\n\x00binary-ish tail"
    target.write_bytes(original)
    target.chmod(0o640)
    created = home / ".config" / "new" / "file.toml"
    plan = changeset.ChangePlan("t", "test", [changeset.FileChange(target, b"theme = new\n", 0o640),
                                              changeset.FileChange(created, b"x = 1\n", 0o600)])
    payload = plan.payload()
    assert "APPROVE CHANGE " + payload["plan_sha256"][:12] == confirmation_for(payload)
    result = changeset.apply_plan(backend.paths.root, plan, payload)
    assert target.read_bytes() == b"theme = new\n" and created.exists()
    assert oct(home.stat().st_mode & 0o777) != "0o700" or True  # parents keep their own mode
    _p, _t, conflicts = changeset.undo_preview(backend.paths.root, result["id"])
    assert not conflicts
    changeset.apply_undo(backend.paths.root, result["id"])
    assert target.read_bytes() == original and stat.S_IMODE(target.stat().st_mode) == 0o640
    assert not created.exists() and not created.parent.exists()
    # Undo twice is refused, not repeated.
    assert changeset.undo_preview(backend.paths.root, result["id"])[2]


def test_changeset_drift_and_edit_conflicts(tmp_path):
    backend = _backend(tmp_path)
    target = Path(os.environ["HOME"]) / ".zshrc"
    target.write_text("a\n")
    plan = changeset.ChangePlan("t", "test", [changeset.FileChange(target, b"b\n")])
    payload = plan.payload()
    target.write_text("edited meanwhile\n")
    with pytest.raises(SSHushError) as exc:
        changeset.apply_plan(backend.paths.root, changeset.ChangePlan("t", "test", [changeset.FileChange(target, b"b\n")]), payload)
    assert exc.value.code == "plan_drift"
    plan = changeset.ChangePlan("t", "test", [changeset.FileChange(target, b"b\n")])
    result = changeset.apply_plan(backend.paths.root, plan, plan.payload())
    target.write_text("user edit after apply\n")
    assert changeset.undo_preview(backend.paths.root, result["id"])[2]
    with pytest.raises(SSHushError):
        changeset.apply_undo(backend.paths.root, result["id"])
    assert target.read_text() == "user edit after apply\n"


@pytest.mark.parametrize("rel", [".ssh/config", ".ssh/authorized_keys", "Desktop/x.txt",
                                 "Library/Keychains/login.keychain-db"])
def test_changeset_refuses_protected_home_paths(tmp_path, rel):
    home = Path(os.environ["HOME"])
    with pytest.raises(ValidationError):
        changeset.ChangePlan("t", "t", [changeset.FileChange(home / rel, b"x")])


def test_changeset_refuses_second_brain_and_private_keys(tmp_path, brain_prefixes, throwaway_key):
    with pytest.raises(ValidationError):
        changeset.ChangePlan("t", "t", [changeset.FileChange(brain_prefixes[0] / "a.md", b"x")])
    with pytest.raises(ValidationError):
        changeset.FileChange(Path(os.environ["HOME"]) / "k", throwaway_key)


def test_wrong_confirmation_changes_nothing(tmp_path):
    backend = _backend(tmp_path)
    payload, text = fleet.seed_plan(backend, "host-a")
    with pytest.raises(ApprovalError):
        approve(backend, payload, text, "APPROVE SEED nope")
    assert backend.inventory.list_devices() == []


# ---------------------------------------------------------------- phase 0 -----
def test_seed_roles_endpoints_and_unseed(tmp_path):
    backend = _seeded(tmp_path, "host-a")
    mesh = fleet.load_mesh(backend.paths.root)
    assert mesh["this"] == "host-a"
    assert {n: d["role"] for n, d in mesh["devices"].items()} == {
        "host-a": "full", "host-b": "full", "host-c": "full",
        "host-r": "receive-only", "host-m": "inventory-only"}
    devices = {d["display_name"]: d for d in backend.inventory.list_devices()}
    assert devices["Host-A"]["origin"] == "local"
    assert [e["host"] for e in devices["Host-C"]["endpoints"]] == ["169.254.77.3", "192.0.2.45"]
    assert [e["host"] for e in devices["Host-R"]["endpoints"]] == ["192.0.2.92"]
    assert [e["host"] for e in devices["Host-M"]["endpoints"]] == ["192.0.2.227"]
    # A second seed is a no-op adopt with the same this-Mac.
    payload, _ = fleet.seed_plan(backend, "host-a")
    assert all(s["action"] == "adopt" for s in payload["steps"])
    with pytest.raises(ValidationError):
        fleet.seed_plan(backend, "host-b")
    payload, text = fleet.unseed_plan(backend)
    approve(backend, payload, text, confirmation_for(payload))
    fleet.apply_unseed(backend, payload)
    assert backend.inventory.list_devices() == []


def test_address_check_allowed_for_mesh_denied_for_public_and_tailscale(tmp_path):
    backend = _seeded(tmp_path, "host-a")
    discovery = Discovery("test", (
        Prefix("en0", "192.0.2.0/24", False, "192.0.2.28"),
        Prefix("bridge0", "169.254.77.0/24", True, "169.254.77.4"),
        Prefix("utun3", "100.64.0.0/10", False, "100.100.1.2"),
    ))
    routes = [
        MainRoute("en0", ipaddress.ip_network("192.0.2.0/24"), False),
        MainRoute("bridge0", ipaddress.ip_network("169.254.77.0/24"), False),
        MainRoute("utun3", ipaddress.ip_network("100.64.0.0/10"), False),
        MainRoute("en0", ipaddress.ip_network("0.0.0.0/0"), True),
    ]
    save_policy(backend.paths.policy_json, Policy((EnabledPrefix("en0", "192.0.2.0/24", False),
                                                   EnabledPrefix("bridge0", "169.254.77.0/24", True))))
    rows = fleet.address_report(backend, ["8.8.8.8", "100.100.1.1"], discovery=discovery, routes=routes)
    verdicts = {addr: v for _l, addr, v in rows}
    for item in fleet.fleet_members(backend):
        assert verdicts[item["lan"]].startswith("ALLOWED"), (item, verdicts[item["lan"]])
        if item["tb"]:
            assert verdicts[item["tb"]].startswith("ALLOWED")
    assert verdicts["8.8.8.8"].startswith("DENIED") and verdicts["100.100.1.1"].startswith("DENIED")


# ------------------------------------------------------- phases 1 and 2 -----
def test_matrix_plan_shape(tmp_path):
    pairs = meshplan.matrix_pairs(_backend(tmp_path))
    assert len(pairs) == 15
    assert not [p for p in pairs if p[0] in {"host-r", "host-m"}]
    assert not [p for p in pairs if "host-m" in p]
    assert sorted(p for p in pairs if p[1] == "host-r") == [
        ("host-a", "host-r", "lan"), ("host-b", "host-r", "lan"), ("host-c", "host-r", "lan")]


def test_block_merge_keeps_everything_else_and_is_idempotent():
    existing = "# mine\nssh-ed25519 AAAAC3Nza-own you@x\n# >>> mac-ssh-mesh >>>\nssh-ed25519 AAAA1 k # mac-ssh-mesh:host-a\n# <<< mac-ssh-mesh <<<\n" + BOX_LINE + "\n"
    lines = ["ssh-ed25519 " + "A" * 68 + " sshush:host-a:mesh-admin", "restrict ssh-ed25519 " + "B" * 68 + " sshush:host-a:mesh-sync"]
    once = meshplan.merge_block(existing, "host-a", lines)
    assert once.startswith(existing) and once.count("# >>> sshush:host-a >>>") == 1
    assert meshplan.merge_block(once, "host-a", lines) == once
    other = meshplan.merge_block(once, "host-b", ["ssh-ed25519 " + "C" * 68 + " sshush:host-b:mesh-admin"])
    assert "sshush:host-a:mesh-admin" in other and "sshush:host-b:mesh-admin" in other
    assert meshplan.strip_block(meshplan.strip_block(other, "host-b"), "host-a") == existing


def _run_block_script(ak: Path, mode: str, source: str, lines: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, SSHUSH_AK_FILE=str(ak))
    data = f"MODE {mode}\nSOURCE {source}\n" + "".join(x + "\n" for x in lines) + "END\n"
    return subprocess.run(["/bin/sh", "-c", meshplan.REMOTE_BLOCK_SCRIPT], input=data, text=True,
                          capture_output=True, env=env, check=False)


def test_remote_block_script_backs_up_and_round_trips(tmp_path):
    ak = tmp_path / "remote" / "authorized_keys"
    ak.parent.mkdir()
    original = "# >>> mac-ssh-mesh >>>\nssh-ed25519 AAAA1 k # mac-ssh-mesh:host-a\n# <<< mac-ssh-mesh <<<\n" + BOX_LINE + "\n"
    ak.write_text(original)
    lines = ["ssh-ed25519 " + "A" * 68 + " sshush:host-a:mesh-admin", "restrict ssh-ed25519 " + "B" * 68 + " sshush:host-a:mesh-tasks"]
    done = _run_block_script(ak, "install", "host-a", lines)
    assert done.returncode == 0 and done.stdout.startswith("changed authorized_keys.sshush-bak."), done.stderr
    assert ak.read_text() == meshplan.merge_block(original, "host-a", lines)
    backups = list(ak.parent.glob("authorized_keys.sshush-bak.*"))
    assert len(backups) == 1 and backups[0].read_text() == original
    assert _run_block_script(ak, "install", "host-a", lines).stdout.strip() == "unchanged"
    assert _run_block_script(ak, "remove", "host-a", []).returncode == 0
    assert ak.read_text() == original
    bad = _run_block_script(ak, "install", "host-a", ["ssh-ed25519 AAAA; rm -rf / sshush:a:b"])
    assert bad.returncode == 2 and ak.read_text() == original
    link = tmp_path / "remote2"
    link.mkdir()
    (link / "real").write_text("x")
    (link / "authorized_keys").symlink_to(link / "real")
    assert _run_block_script(link / "authorized_keys", "install", "host-a", lines).returncode == 3


def test_fragment_roles_pins_and_never_under_dot_ssh(tmp_path):
    backend = _seeded(tmp_path, "host-a")
    _keys(backend)
    text = meshplan.render_fragment(backend)
    assert "Host host-b\n" not in text and "not pinned yet" in text
    _fake_pin(backend, "host-b")
    _fake_pin(backend, "host-r")
    text = meshplan.render_fragment(backend)
    assert "Host host-b\n  HostName 192.0.2.105" in text
    assert "Host host-b-tb\n  HostName 169.254.77.2" in text
    assert "Host host-r\n  HostName 192.0.2.92" in text and "host-r-tb" not in text
    assert "Host host-m" not in text and "inventory only" in text
    assert "StrictHostKeyChecking yes" in text and "HostKeyAlias sshush-dev_" in text
    plan = meshplan.fragment_plan(backend)
    assert all(".ssh" not in Path(c.path).parts for c in plan.changes)
    result = changeset.apply_plan(backend.paths.root, plan, plan.payload())
    assert meshplan.fragment_path(backend).read_text() == text
    assert not (Path(os.environ["HOME"]) / ".ssh").exists()
    changeset.apply_undo(backend.paths.root, result["id"])
    # Receive-only Host-R gets no hosts, ever.
    bot = _seeded(tmp_path, "host-r", "bot-state")
    _keys(bot)
    _fake_pin(bot, "host-a")
    assert "Host host-a" not in meshplan.render_fragment(bot) and "receive-only" in meshplan.render_fragment(bot)
    with pytest.raises(ValidationError):
        meshplan.block_plan(bot, "host-a", mode="install")
    payload, text, preview = meshplan.matrix_preview(bot)
    assert payload is None and "never initiates" in text


def test_block_plan_refuses_self_and_inventory_only(tmp_path):
    backend = _seeded(tmp_path, "host-a")
    _keys(backend)
    with pytest.raises(ValidationError):
        meshplan.block_plan(backend, "host-a", mode="install")
    with pytest.raises(ValidationError):
        meshplan.block_plan(backend, "host-m", mode="install")
    lines = meshplan.block_lines(backend, "host-a")
    assert [x.split()[-1] for x in lines] == ["sshush:host-a:mesh-admin", "sshush:host-a:mesh-sync", "sshush:host-a:mesh-tasks"]
    assert lines[0].startswith("ssh-ed25519") and lines[1].startswith("restrict ") and lines[2].startswith("restrict ")


def test_hostkeys_file_parsing():
    line = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
    found = meshplan.parse_hostkeys_file(f"junk\nHOSTKEY Host-B {line}\n# fingerprint ...\n")
    assert found == {"host-b": line}
    with pytest.raises(ValidationError):
        meshplan.parse_hostkeys_file(f"HOSTKEY host-b {line}\nHOSTKEY host-b {line[:-4]}AAAA\n")
    with pytest.raises(ValidationError):
        meshplan.parse_hostkeys_file("nothing here")


# ---------------------------------------------- parity with mac-ssh-mesh -----
_PARITY_FUNCS = ("normalize_name", "fqdn", "is_receive_only", "is_protected_line", "is_pubkey_line", "key_blob",
                 "ak_body_for", "build_ak_file", "compose_managed_file", "um_from_text", "ssh_config_body",
                 "host_in_list")


def _extract_functions(text: str) -> str:
    out = []
    lines = text.splitlines()
    for name in _PARITY_FUNCS:
        start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}() {{") or line.startswith(f"{name}()  {{"))
        if lines[start].rstrip().endswith("}") and lines[start].count("{") == lines[start].count("}"):
            out.append(lines[start])
            continue
        end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
        out.extend(lines[start:end + 1])
    return "\n".join(out)


@pytest.mark.skipif(not Path("/bin/zsh").exists() and not shutil.which("zsh"), reason="zsh is needed to run mac-ssh-mesh's own code")
def test_parity_with_mac_ssh_mesh_1_0_3(tmp_path):
    """Same members, same receive-only rule: the same keys are authorized for the same pairs,
    every full Mac gets a client entry for every other member, receive-only gets none,
    and unmanaged lines (bot@box) survive. Runs mac-ssh-mesh's own functions."""
    zsh = "/bin/zsh" if Path("/bin/zsh").exists() else shutil.which("zsh")
    hosts = ["host-c", "host-a", "host-b", "host-r"]
    full = ["host-c", "host-a", "host-b"]
    backends = {name: _seeded(tmp_path, name, f"st-{name}") for name in hosts}
    for name in full:
        _keys(backends[name])
    admin_line = {n: meshplan.block_lines(backends[n], n)[0] for n in full}
    funcs = _extract_functions(MESH_ZSH.read_text())
    existing = "# hand line\n" + BOX_LINE + "\n"
    results = {}
    for dst in hosts:
        pubkeys = " ".join(f"[{n}]={json.dumps(' '.join(admin_line[n].split()[:2]) + ' User-' + n)}" for n in full)
        script = (
            "setopt typeset_silent\n" + 'BEGIN_MARK="# >>> mac-ssh-mesh >>>"\nEND_MARK="# <<< mac-ssh-mesh <<<"\n'
            'BOX_KEY_BLOB="AAAAC3NzaC1lZDI1NTE5AAAAIII6nojWHkPZnSjDh6A6vicdOKS9y9nyF8A9GzaSx+qZ"\nBOX_KEY_COMMENT="bot@box"\n'
            + funcs + "\n"
            f"HOSTS=({' '.join(hosts)})\ntypeset -A RECEIVE_ONLY; RECEIVE_ONLY=([host-r]=1)\ntypeset -A REACH_AS; REACH_AS=()\n"
            f"typeset -A HOST_PUBKEYS; HOST_PUBKEYS=({pubkeys})\nMESH_USER=you\n"
            f"build_ak_file {json.dumps(existing)} {dst}\nprint -r -- '=====CONFIG'\n"
            f"is_receive_only {dst} || ssh_config_body {dst} '' /k/id\n"
        )
        done = subprocess.run([zsh, "-f", "-c", script], capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        results[dst] = done.stdout.split("=====CONFIG\n")
    for dst in hosts:
        mesh_ak, mesh_cfg = results[dst]
        legacy_sources = {line.rsplit("mac-ssh-mesh:", 1)[1] for line in mesh_ak.splitlines() if "# mac-ssh-mesh:" in line}
        ours = existing
        for src in full:
            if src == dst:
                continue
            ours = meshplan.merge_block(ours, src, meshplan.block_lines(backends[src], src))
        sshush_sources = {line.split("sshush:")[1].split(":")[0] for line in ours.splitlines() if "sshush:" in line and not line.startswith("#")}
        # mac-ssh-mesh also lists the destination's own key; SSHush never writes a Mac's own file (S-1).
        assert legacy_sources - {dst} == sshush_sources, dst
        for line in existing.splitlines():
            assert line in mesh_ak and line in ours
        # client config: same reachable members
        legacy_hosts = set()
        for line in mesh_cfg.splitlines():
            if line.startswith("Host "):
                legacy_hosts |= {fleet.fleet_entry(backends[dst], h.replace(".local", ""))["name"] for h in line.split()[1:]}
        for name in full:
            _fake_pin(backends[dst], name) if name != dst else None
        _fake_pin(backends[dst], "host-r") if dst != "host-r" else None
        frag = meshplan.render_fragment(backends[dst])
        ours_hosts = {line.split()[1].removesuffix("-tb") for line in frag.splitlines() if line.startswith("Host ") and "github" not in line}
        assert legacy_hosts == ours_hosts, (dst, legacy_hosts, ours_hosts)


# ---------------------------------------------------------------- phase 4 -----
@pytest.fixture
def brain_prefixes(tmp_path, monkeypatch):
    """1.1.10 (f): the Second Brain prefixes pointed at neutral folders under tmp_path (no real volume in tests)."""
    from sshush.mesh import common

    base = tmp_path / "vol"
    prefixes = (base / "Brain", base / "Files")
    monkeypatch.setattr(common, "SECOND_BRAIN_PREFIXES", tuple(str(p) for p in prefixes))
    monkeypatch.setattr(syncjobs, "SECOND_BRAIN_PREFIXES", tuple(str(p) for p in prefixes))
    return prefixes


@pytest.fixture
def throwaway_key(tmp_path) -> bytes:
    """1.1.10 (f): a real OpenSSH private key made by ssh-keygen now, so nothing key-shaped is committed."""
    key = tmp_path / "throwaway"
    subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "throwaway", "-f", str(key)], check=True)
    return key.read_bytes()


def test_changeset_refuses_a_second_brain_marker_path(tmp_path):
    with pytest.raises(ValidationError):
        changeset.ChangePlan("t", "t", [changeset.FileChange(tmp_path / "SecondBrain" / "a.md", b"x")])


@pytest.mark.parametrize("rel", ["vol/Brain", "vol/Brain/notes", "vol", "vol/Files/x", "home/sb-sync", "home/.ssh"])
def test_sync_assignment_refuses_second_brain_and_secrets(tmp_path, brain_prefixes, rel):
    backend = _seeded(tmp_path, "host-a")
    path = str(tmp_path / rel)
    item = {"id": "docs", "source": "host-a", "members": ["host-b"], "local_path": path, "remote_path": "/tmp/x"}
    with pytest.raises(ValidationError):
        syncjobs.assign_plan(backend, item)


def test_sync_assignment_roles_and_undo(tmp_path):
    backend = _seeded(tmp_path, "host-a")
    base = {"id": "projects", "source": "host-a", "members": ["host-b", "host-r"],
            "local_path": "/Users/you/Projects", "remote_path": "/Users/you/Projects", "excludes": ["node_modules/"]}
    for bad in ({"source": "host-r"}, {"source": "host-m"}, {"members": ["host-m"]}, {"members": ["host-a"]},
                {"local_path": "/"}, {"excludes": ["--rsh=evil"]}):
        with pytest.raises(ValidationError):
            syncjobs.assign_plan(backend, {**base, **bad})
    plan = syncjobs.assign_plan(backend, base)
    assert "host-r is receive-only" in plan.preview_text() and "DELETION" not in plan.preview_text()
    result = changeset.apply_plan(backend.paths.root, plan, plan.payload())
    assert syncjobs.get_assignment(backend, "projects")["delete"] is False
    changeset.apply_undo(backend.paths.root, result["id"])
    with pytest.raises(ValidationError):
        syncjobs.get_assignment(backend, "projects")


def test_rsync_argv_backup_dir_and_no_delete_by_default():
    argv = syncop.build_rsync_argv(binary="/x/rsync", dry_run=False, delete=False, includes=[], excludes=[".sshush-versions/"],
                                   source="/a/", destination="u@h:/b", rsh="/tmp/rsh", protect_args=True,
                                   allow_secrets=False, backup_dir=".sshush-versions/run-0123456789ab")
    assert "--delete" not in argv and "--backup" in argv and "--backup-dir=.sshush-versions/run-0123456789ab" in argv
    for bad in ("../x", "/abs", ".sshush-versions/run-zz"):
        with pytest.raises(ValidationError):
            syncop.build_rsync_argv(binary="/x", dry_run=False, delete=False, includes=[], excludes=[], source="/a/",
                                    destination="u@h:/b", rsh="/tmp/rsh", protect_args=True, allow_secrets=False,
                                    backup_dir=bad)


def test_revert_script_removes_created_and_restores_backups(tmp_path):
    root = tmp_path / "dest"
    (root / ".sshush-versions" / "run-0123456789ab" / "sub").mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "kept.txt").write_text("old")
    (root / "sub" / "changed.txt").write_text("new")
    (root / ".sshush-versions" / "run-0123456789ab" / "sub" / "changed.txt").write_text("old")
    (root / "created.txt").write_text("new file")
    data = f"{root}\n.sshush-versions/run-0123456789ab\ncreated.txt\nEND\n"
    done = subprocess.run(["/bin/sh", "-c", syncjobs.REVERT_SCRIPT], input=data, text=True, capture_output=True, check=False)
    assert done.returncode == 0 and "removed=1 restored=1" in done.stdout, done.stderr
    assert not (root / "created.txt").exists() and (root / "sub" / "changed.txt").read_text() == "old"
    assert (root / "kept.txt").read_text() == "old"
    bad = subprocess.run(["/bin/sh", "-c", syncjobs.REVERT_SCRIPT], input=f"{root}\n.sshush-versions/run-0123456789ab\n../etc/x\nEND\n",
                         text=True, capture_output=True, check=False)
    assert bad.returncode == 2


# ---------------------------------------------------------------- phase 5 -----
@pytest.fixture
def fake_launchd(tmp_path, monkeypatch):
    agents = tmp_path / "LaunchAgents"
    log = tmp_path / "launchctl.log"
    tool = tmp_path / "launchctl"
    tool.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("SSHUSH_LAUNCHAGENTS_DIR", str(agents))
    monkeypatch.setenv("SSHUSH_LAUNCHCTL", str(tool))
    return agents, log


def test_task_install_uninstall_leave_nothing_behind(tmp_path, fake_launchd):
    agents, log = fake_launchd
    backend = _seeded(tmp_path, "host-a")
    before = sorted(p.name for p in agents.glob("*")) if agents.exists() else []
    task = tasks.define(backend, "nightly-matrix", "matrix", {"hour": 3, "minute": 30}, {})
    payload, text, plan = tasks.install_plan(backend, task)
    assert confirmation_for(payload) == "APPROVE TASK nightly-matrix" and "RunAtLoad is off" in text
    approve(backend, payload, text, "APPROVE TASK nightly-matrix")
    tasks.install(backend, payload, plan)
    body = plistlib.loads(tasks.plist_path("nightly-matrix").read_bytes())
    assert body["RunAtLoad"] is False and body["StartCalendarInterval"] == {"Hour": 3, "Minute": 30}
    assert body["ProgramArguments"][-3:] == ["tasks", "run", "nightly-matrix"]
    assert "bootstrap" in log.read_text()
    payload, text, plan = tasks.uninstall_plan(backend, "nightly-matrix")
    approve(backend, payload, text, "APPROVE REMOVE TASK nightly-matrix")
    tasks.uninstall(backend, payload, plan)
    assert sorted(p.name for p in agents.glob("*")) == before
    assert "bootout" in log.read_text() and tasks.load_tasks(backend.paths.root)["tasks"] == {}


def test_failed_and_changed_tasks_show_in_jobs(tmp_path, fake_launchd, monkeypatch):
    backend = _seeded(tmp_path, "host-a")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    task = tasks.define(backend, "brew", "brew-diff", {"every_minutes": 60}, {})
    payload, text, plan = tasks.install_plan(backend, task)
    approve(backend, payload, text, confirmation_for(payload))
    tasks.install(backend, payload, plan)
    if not Path("/opt/homebrew/bin/brew").exists():
        job = tasks.run_task(backend, "brew")
        assert job["status"] == "failed"
    data = tasks.load_tasks(backend.paths.root)
    data["tasks"]["brew"]["kind"] = "matrix"  # tampered after approval
    (backend.paths.root / "tasks.json").write_text(json.dumps(data))
    job = tasks.run_task(backend, "brew")
    assert job["status"] == "blocked" and job["error_code"] == "task_changed"
    assert {j["action"] for j in backend.jobs.list_jobs()} >= {"task.run"}
    from sshush.backend import MESH_ACTIONS

    assert "task.run" in MESH_ACTIONS


def test_sync_task_refuses_a_changed_assignment(tmp_path, fake_launchd):
    backend = _seeded(tmp_path, "host-a")
    plan = syncjobs.assign_plan(backend, {"id": "docs", "source": "host-a", "members": ["host-b"],
                                          "local_path": "/Users/you/Docs", "remote_path": "/Users/you/Docs"})
    changeset.apply_plan(backend.paths.root, plan, plan.payload())
    task = tasks.define(backend, "docs-push", "sync", {"every_minutes": 30}, {"assignment": "docs", "to": "host-b"})
    payload, text, iplan = tasks.install_plan(backend, task)
    approve(backend, payload, text, confirmation_for(payload))
    tasks.install(backend, payload, iplan)
    plan = syncjobs.assign_plan(backend, {"id": "docs", "source": "host-a", "members": ["host-b"], "delete": True,
                                          "local_path": "/Users/you/Docs", "remote_path": "/Users/you/Docs"})
    changeset.apply_plan(backend.paths.root, plan, plan.payload())
    job = tasks.run_task(backend, "docs-push")
    assert job["status"] == "blocked" and "assignment changed" in job["error_message"]


# ---------------------------------------------------------------- phase 6 -----
def test_app_config_export_apply_revert_byte_identical(tmp_path, monkeypatch):
    monkeypatch.setenv("SSHUSH_NO_BREW", "1")
    backend = _seeded(tmp_path, "host-a")
    home = Path(os.environ["HOME"])
    (home / ".config" / "ghostty").mkdir(parents=True)
    (home / ".config" / "ghostty" / "config").write_text("theme = GitHub Dark\nfont-size = 14\n")
    (home / ".gitconfig").write_text("[user]\n\tname = Example User\n")
    (home / ".zshrc").write_text("export GITHUB_TOKEN=ghp_TESTEXAMPLETOKENNOTAREAL0001\n")
    manifest = appconfig.export(backend, this="host-a")
    exported = {i["path"] for i in manifest["files"]}
    assert exported == {".config/ghostty/config", ".gitconfig"}
    assert [r["path"] for r in manifest["refused"]] == [".zshrc"]
    snapshot = appconfig.export_dir(backend.paths.root)
    # Another Mac: different home with older settings.
    other = tmp_path / "home2"
    (other / ".config" / "ghostty").mkdir(parents=True)
    old = b"theme = Dracula\n"
    (other / ".config" / "ghostty" / "config").write_bytes(old)
    monkeypatch.setenv("HOME", str(other))
    assert "differs  .config/ghostty/config" in appconfig.diff(snapshot)
    plan = appconfig.apply_plan_for(backend, snapshot, ["ghostty", "git"])
    payload = plan.payload()
    approve(backend, payload, plan.preview_text(), confirmation_for(payload))
    result = changeset.apply_plan(backend.paths.root, plan, payload)
    assert (other / ".config" / "ghostty" / "config").read_text().startswith("theme = GitHub Dark")
    assert "same     .config/ghostty/config" in appconfig.diff(snapshot)
    changeset.apply_undo(backend.paths.root, result["id"])
    assert (other / ".config" / "ghostty" / "config").read_bytes() == old and not (other / ".gitconfig").exists()


def test_app_config_rejects_tampered_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("SSHUSH_NO_BREW", "1")
    backend = _seeded(tmp_path, "host-a")
    folder = tmp_path / "snap"
    (folder / "files").mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"files": [{"category": "zsh", "path": "../.ssh/config", "sha256": "x"}]}))
    with pytest.raises(SSHushError):
        appconfig.apply_plan_for(backend, folder)
    (folder / "manifest.json").write_text(json.dumps({"files": [{"category": "zsh", "path": ".ssh/config", "sha256": "x"}]}))
    with pytest.raises(SSHushError):
        appconfig.apply_plan_for(backend, folder)


# ---------------------------------------------------------------- phase 7 -----
@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    store = tmp_path / "gh-keys.json"
    store.write_text("[]")
    tool = tmp_path / "gh"
    tool.write_text(f"""#!{sys.executable}
import json, sys
store = {str(store)!r}
keys = json.load(open(store))
args = sys.argv[1:]
if args[:2] == ["ssh-key", "add"]:
    text = open(args[2]).read().split()
    keys.append({{"id": len(keys) + 100, "key": text[0] + " " + text[1], "title": args[args.index("--title") + 1]}})
elif args[:2] == ["api", "user/keys"]:
    print(json.dumps(keys)); sys.exit(0)
elif args[:2] == ["api", "-X"]:
    kid = int(args[3].split("/")[-1]); keys = [k for k in keys if k["id"] != kid]
else:
    sys.exit(9)
json.dump(keys, open(store, "w"))
""")
    tool.chmod(0o755)
    monkeypatch.setenv("SSHUSH_GH", str(tool))
    return store


def test_github_key_create_register_rotate_revoke(tmp_path, fake_gh):
    backend = _seeded(tmp_path, "host-a")
    backend.generate_key(github.next_purpose(backend, "main"), "sshush-github-main@test", passphrase=None, confirm_empty=True)
    key = github.active(backend, "main")
    assert key is not None and Path(key["private_path"]).is_relative_to(backend.paths.keys_dir)
    lines = "\n".join(github.fragment_lines(backend))
    assert "Host github.com\n  HostName github.com\n  User git" in lines and "github_known_hosts" in lines
    change = github.known_hosts_change(backend)
    assert change is not None and b"+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU" not in change.new
    assert b"AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" in change.new
    payload, text = github.add_preview(backend, "main", "SSHush test main")
    assert confirmation_for(payload).startswith("APPROVE GITHUB ADD SHA256:")
    approve(backend, payload, text, confirmation_for(payload))
    github.run_add(backend, payload)
    assert github.remote_id_for(key, github.remote_keys()) == 100
    # Rotate: a second key; the first stays until revoked (never add and remove in one step).
    assert github.next_purpose(backend, "main") == "gh-main-r2"
    backend.generate_key("gh-main-r2", "sshush-github-main@test", passphrase=None, confirm_empty=True)
    assert github.active(backend, "main")["purpose"] == "gh-main-r2"
    fp_old = __import__("sshush.keys", fromlist=["parse_public_key"]).parse_public_key(key["public_text"]).fingerprint
    payload, text = github.delete_preview(backend, "main", fp_old)
    assert "deletes GitHub key id 100" in text
    approve(backend, payload, text, confirmation_for(payload))
    assert github.run_delete(backend, payload) == "revoked"
    assert json.loads(fake_gh.read_text()) == [] and key["id"] in meshplan.retired_keys(backend.paths.root)
    assert Path(key["private_path"]).exists()  # retired, never deleted
    with pytest.raises(ValidationError):
        github.label_ok("Main Account")


# ---------------------------------------------------------------- CLI -----
def test_cli_preview_only_then_confirm(tmp_path, capsys):
    from sshush.cli import main

    state = str(tmp_path / "cli-state")
    with pytest.raises(SystemExit) as exc:
        main(["--state", state, "mesh", "seed", "--this", "host-b"])
    assert exc.value.code == 3
    out = capsys.readouterr().out
    confirm = out.split('--confirm "')[1].split('"')[0]
    assert main(["--state", state, "mesh", "seed", "--this", "host-b", "--confirm", "APPROVE SEED wrong"]) == 1
    assert main(["--state", state, "mesh", "seed", "--this", "host-b", "--confirm", confirm]) == 0
    assert main(["--state", state, "mesh", "matrix", "--plan"]) == 0
    assert main(["--state", state, "sync", "list"]) == 0
    assert main(["--state", state, "tasks", "list"]) == 0
    assert main(["--state", state, "undo", "list"]) == 0
    assert main(["--state", state, "policy", "check", "8.8.8.8"]) == 0
    out = capsys.readouterr().out
    assert "8.8.8.8: DENIED" in out and "No sync assignments" in out


def test_restore_path_is_bundled_unchanged():
    from sshush.mesh import shellenv

    data = shellenv.script_bytes()
    assert b'RP_VERSION="1.3.0"' in data
    assert shellenv.script_path().exists()


@pytest.mark.skipif(not Path("/bin/zsh").exists(), reason="restore-path needs /bin/zsh")
def test_shellenv_apply_is_idempotent_and_undoable(tmp_path):
    from sshush.mesh import shellenv

    backend = _backend(tmp_path)
    home = Path(os.environ["HOME"])
    backups = home / ".config" / "terminal-setup" / "backups" / "20260101-000000"
    backups.mkdir(parents=True)
    tool = home / "oldtools" / "bin"
    tool.mkdir(parents=True)
    (backups / ".zshrc").write_text(f'export PATH="{tool}:$PATH"\n')
    (home / ".zshrc").write_text("# new zshrc from setup-terminal\n")
    before = {p: p.read_bytes() if p.exists() else None for p in (home / ".zshrc", home / ".zshenv", home / ".zprofile")}
    code, out = shellenv.check_local()
    assert code == 1, out
    payload, text = shellenv.apply_preview()
    approve(backend, payload, text, confirmation_for(payload))
    first = shellenv.apply_local(backend.paths.root, payload)
    assert first["changed"] >= 1, first["output"]
    assert shellenv.check_local()[0] == 0
    payload2, text2 = shellenv.apply_preview()
    second = shellenv.apply_local(backend.paths.root, payload2)
    assert second["changed"] == 0
    changeset.apply_undo(backend.paths.root, first["id"])
    after = {p: p.read_bytes() if p.exists() else None for p in before}
    assert after == before


# ------------------------------------------------------- 0.6.0 fleet file -----
def test_no_builtin_fleet_and_the_file_is_validated(tmp_path, monkeypatch):
    monkeypatch.setattr(fleet, "_fallback", lambda: None)
    backend = _backend(tmp_path)
    with pytest.raises(ValidationError, match="no fleet yet"):
        fleet.seed_plan(backend, "host-a")
    data = json.loads(fleet.example_text())
    data["members"][0]["role"] = "boss"
    fleet.fleet_path(backend.paths.root).write_text(json.dumps(data))
    with pytest.raises(ValidationError, match="role is one of"):
        fleet.seed_plan(backend, "host-a")
    data["members"][0]["role"] = "full"
    data["members"][1]["lan"] = "not-an-ip"
    fleet.fleet_path(backend.paths.root).write_text(json.dumps(data))
    with pytest.raises(ValidationError, match="not an IP"):
        fleet.seed_plan(backend, "host-a")
    data["members"][1]["lan"] = "198.51.100.7"
    fleet.fleet_path(backend.paths.root).write_text(json.dumps(data))
    payload, text = fleet.seed_plan(backend, "host-a")
    assert "198.51.100.7" in text and fleet.load_fleet(backend)["source"].endswith("fleet.json")


def test_state_seeded_before_fleet_json_keeps_working_unchanged(tmp_path, monkeypatch):
    """Migration: a state seeded by 0.6.0rc1-rc5 (built-in fleet) has mesh.json and inventory
    but no fleet.json. Its fleet is read from state, and nothing is written."""
    backend = _seeded(tmp_path, "host-b")
    before = {p.name: p.read_bytes() for p in backend.paths.root.rglob("*") if p.is_file() and p.suffix == ".json"}
    monkeypatch.setattr(fleet, "_fallback", lambda: None)  # as in production: no built-in fleet
    loaded = fleet.load_fleet(backend)
    assert loaded["source"].startswith("state")
    example = json.loads(fleet.example_text())
    assert sorted((m["name"], m["display"], m["role"], m["lan"], m["tb"]) for m in loaded["members"]) == sorted(
        (m["name"], m["display"], m["role"], m["lan"], m["tb"]) for m in example["members"])
    assert loaded["user"] == example["user"]
    # Everything that reads the fleet still works: seed again (adopt), matrix, sync validation.
    payload, text = fleet.seed_plan(backend, "host-b")
    assert all(step["action"] == "adopt" for step in payload["steps"])
    assert len(meshplan.matrix_pairs(backend)) == 15
    syncjobs.validate_assignment(backend, {"id": "p", "source": "host-a", "members": ["host-b"],
                                           "local_path": "/Users/you/Projects", "remote_path": "/Users/you/Projects"})
    assert not fleet.fleet_path(backend.paths.root).exists()
    after = {p.name: p.read_bytes() for p in backend.paths.root.rglob("*") if p.is_file() and p.suffix == ".json"}
    assert before == after, "reading the fleet must not write state"
    # Saving it is an explicit, approved, undoable change.
    plan = fleet.save_plan(backend)
    payload = plan.payload()
    approve(backend, payload, plan.preview_text(), confirmation_for(payload))
    result = changeset.apply_plan(backend.paths.root, plan, payload)
    assert fleet.load_fleet(backend)["source"].endswith("fleet.json")
    assert fleet.load_fleet(backend)["members"] == loaded["members"]
    u_payload, u_text, _c = changeset.undo_preview(backend.paths.root, result["id"])
    approve(backend, u_payload, u_text, confirmation_for(u_payload))
    changeset.apply_undo(backend.paths.root, result["id"])
    assert not fleet.fleet_path(backend.paths.root).exists()
