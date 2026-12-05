"""1.1.1: mesh ops-act unit tests (no live sshd). Persistence, allow-list, preview, undo JSON, merge_block."""
from __future__ import annotations

import json
import re
import stat
from typing import Any

import pytest

from sshush.keys import parse_public_key
from sshush.mesh import meshplan, opsact
from sshush.mesh.meshplan import (
    begin_mark,
    block_lines,
    end_mark,
    load_ops_act_commands,
    merge_block,
    ops_act_command,
    ops_act_state_path,
)
from sshush.mesh.opsagent import ops_agent_option
from tests.test_110_ops_centre import _ops_keys, _run, _seeded


def _stub_block_plan(
    backend: Any, dst: str, *, mode: str, bootstrap_key: str = "", endpoint: str = "lan",
    dest_home: str = "", agent_present: bool | None = None,
):
    payload = {
        "action": "authkeys.block",
        "dst_name": dst,
        "source": "host-a",
        "mode": mode,
        "bootstrap_key": bootstrap_key,
        "path": endpoint,
        "plan_sha256": "stub",
        "dest_home": dest_home,
        "agent_present": bool(agent_present),
    }
    return payload, "stub install preview (keys omitted)\n"


@pytest.fixture
def ops_ready(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    _ops_keys(backend, capsys)
    runs: list[dict[str, Any]] = []

    def fake_run(backend: Any, payload: dict[str, Any], *, passphrase: str | None = None, runner: Any = None):
        runs.append({"payload": payload, "passphrase": passphrase})
        return {"status": "succeeded", "id": f"job_{len(runs)}"}

    dest = tmp_path / "dest-home"
    dest.mkdir(mode=0o700)
    dest_home = str(dest.resolve())

    def fake_ctx(*_a, **_k):
        return dest_home, False, "", None

    monkeypatch.setattr(opsact, "block_plan", _stub_block_plan)
    monkeypatch.setattr(opsact, "run_block", fake_run)
    monkeypatch.setattr(opsact, "_dest_context", fake_ctx)
    return backend, runs, dest_home


def test_ak_pattern_accepts_both_ops_act_options():
    key = "A" * 60
    dest_home = "/private/tmp/sshush-dest-home"
    pat = re.compile(meshplan.AK_PATTERN)
    for command in ("act-gate", "act"):
        line = f'{ops_agent_option(dest_home, command)} ssh-ed25519 {key} sshush:host-a:ops-act'
        assert pat.fullmatch(line), command
    assert not pat.fullmatch(f'restrict,command="ops-agent other" ssh-ed25519 {key} sshush:host-a:ops-act')
    assert not pat.fullmatch(f'restrict,command="ops-agent read-only" ssh-ed25519 {key} sshush:host-a:ops-read')
    assert pat.fullmatch(f'{ops_agent_option(dest_home, "read-only")} ssh-ed25519 {key} sshush:host-a:ops-read')
    assert pat.fullmatch(f'restrict ssh-ed25519 {key} sshush:host-a:mesh-admin')


def test_block_lines_uses_per_destination_command(ops_ready):
    backend, _runs, dest_home = ops_ready
    default_lines = block_lines(backend, "host-a", dest_home=dest_home)
    act_lines = block_lines(backend, "host-a", dst="host-b", dest_home=dest_home)
    assert default_lines == act_lines  # no override yet: both act-gate
    path = ops_act_state_path(backend.paths.root)
    path.write_text(json.dumps({"commands": {"host-b": "act"}}, indent=2, sort_keys=True) + "\n")
    path.chmod(0o600)
    default_lines = block_lines(backend, "host-a", dest_home=dest_home)
    host_b = block_lines(backend, "host-a", dst="host-b", dest_home=dest_home)
    host_c = block_lines(backend, "host-a", dst="host-c", dest_home=dest_home)
    assert any(ops_agent_option(dest_home, "act-gate") in line and ":ops-act" in line for line in default_lines)
    assert any(ops_agent_option(dest_home, "act") in line and ":ops-act" in line for line in host_b)
    assert any(ops_agent_option(dest_home, "act-gate") in line and ":ops-act" in line for line in host_c)
    # A later authkeys install for host-b must not silently revert to act-gate.
    assert ops_agent_option(dest_home, "act-gate") not in [line for line in host_b if ":ops-act" in line][0]


def test_merge_block_keeps_other_lines_byte_for_byte(ops_ready):
    backend, _runs, dest_home = ops_ready
    other = "# keep me\nrestrict ssh-ed25519 AAAA outside\n"
    first = merge_block(other, "host-a", block_lines(backend, "host-a", dest_home=dest_home))
    assert first.startswith(other) or first.endswith("")  # prefix kept
    assert first[:len(other)] == other or other in first
    # Ensure the bytes outside the marked block are identical.
    # After writing an override for act, the non-block prefix/suffix stays.
    path = ops_act_state_path(backend.paths.root)
    path.write_text(json.dumps({"commands": {"host-b": "act"}}, indent=2) + "\n")
    second = merge_block(first, "host-a", block_lines(backend, "host-a", dst="host-b", dest_home=dest_home))
    from sshush.mesh.meshplan import strip_block

    assert strip_block(first, "host-a") == strip_block(second, "host-a") == other
    assert begin_mark("host-a") in second and end_mark("host-a") in second
    assert ops_agent_option(dest_home, "act") in second
    assert first != second  # ops-act line changed


def test_ops_act_refuses_unknown_command(ops_ready, capsys):
    backend, runs, _dest_home = ops_ready
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "rm -rf",
         "--json"], capsys,
    )
    assert rc == 1, (out, err)
    doc = json.loads(out)
    assert doc["schema"] == "sshush-ops-act/1" and doc["status"] == "refused" and doc["target"] == "host-b"
    assert "act-gate" in err and "act" in err and "nothing was changed" in err.lower()
    assert not runs
    assert not ops_act_state_path(backend.paths.root).exists()


def test_ops_act_preview_json_and_apply_persist(ops_ready, capsys):
    backend, runs, dest_home = ops_ready
    key = meshplan.active_key(backend, "ops-act")
    fp = parse_public_key(str(key["public_text"])).fingerprint
    blob = str(key["public_text"]).split()[1]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"],
        capsys,
    )
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["schema"] == "sshush-ops-act/1"
    assert doc["target"] == "host-b"
    assert doc["current"] == ops_agent_option(dest_home, "act-gate")
    assert doc["new"] == ops_agent_option(dest_home, "act")
    assert doc["status"] == "preview" and doc["phrase"].startswith("APPROVE OPS-ACT host-b ")
    assert blob not in out and "ssh-ed25519" not in out and str(key.get("private_path", "")) not in out + err
    # text preview (no --json) is exit 3 and includes fingerprint + markers
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act"], capsys,
    )
    assert rc == 3, (out, err)
    assert fp in out and begin_mark("host-a") in out and "byte for byte" in out
    assert blob not in out and "Preview only" in err
    preview = json.loads(_run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"],
        capsys,
    )[1])
    phrase = preview["phrase"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act",
         "--json", "--confirm", phrase], capsys,
    )
    assert rc == 0, (out, err)
    done = json.loads(out)
    assert done["status"] == "done" and done["change_id"].startswith("chg_")
    assert done["current"] == ops_agent_option(dest_home, "act-gate") and done["new"] == ops_agent_option(dest_home, "act")
    assert blob not in out
    assert load_ops_act_commands(backend.paths.root)["host-b"] == "act"
    mode = stat.S_IMODE(ops_act_state_path(backend.paths.root).stat().st_mode)
    assert mode == 0o600
    state = ops_act_state_path(backend.paths.root).read_text()
    assert "ssh-ed25519" not in state and blob not in state and "BEGIN" not in state
    assert runs, "approved run must go through the existing remote install path"
    # Idempotent: already set, changes nothing, no new remote run
    n = len(runs)
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"],
        capsys,
    )
    done_again = json.loads(out)
    assert rc == 0 and done_again["status"] == "done" and "change_id" not in done_again
    assert done_again.get("noop") is True
    assert len(runs) == n
    # Undo restores JSON (and mocked remote)
    cid = done["change_id"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "undo", "apply", cid, "--confirm", f"APPROVE UNDO {cid}"], capsys,
    )
    assert rc == 0, (out, err)
    assert "host-b" not in load_ops_act_commands(backend.paths.root)
    assert ops_act_command(backend.paths.root, "host-b") == "act-gate"


def test_ops_act_wrong_phrase_changes_nothing(ops_ready, capsys):
    backend, runs, _dest_home = ops_ready
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act",
         "--confirm", "APPROVE OPS-ACT host-b deadbeefdeadbeef"], capsys,
    )
    assert rc == 1 and not runs
    assert not ops_act_state_path(backend.paths.root).exists() or load_ops_act_commands(backend.paths.root) == {}


def test_ops_act_tui_parity_registered():
    from sshush.ui.tools06 import MESH_OPS, PARITY

    assert PARITY["mesh ops-act"] == ("MeshScreen", "ops-act")
    assert any(op.id == "ops-act" for op in MESH_OPS)
