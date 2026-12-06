"""1.1.2: Ops forced commands use the destination home's absolute ~/.local/bin/ops-agent path."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from sshush.errors import ValidationError
from sshush.mesh import meshplan, opsact
from sshush.mesh.meshplan import begin_mark, block_lines, end_mark, merge_block, strip_block
from sshush.mesh.opsagent import (
    inspect_ops_agent,
    is_bare_ops_option,
    ops_agent_option,
    validate_dest_home,
)
from tests.test_110_ops_centre import PLANTED, PLANTED_MARKERS, _ops_keys, _run, _seeded
from tests.test_112_ops_act import _stub_block_plan


@pytest.fixture
def ops_ready(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    _ops_keys(backend, capsys)
    runs = []
    def fake_run(backend, payload, *, passphrase=None, runner=None):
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


DEST = "/private/tmp/sshush-dest-home"


def test_validate_dest_home_refuses_injection_and_dotdot():
    assert validate_dest_home(DEST) == DEST
    assert validate_dest_home("/Users/you") == "/Users/you"
    for bad in (
        "/tmp/foo bar",
        '/tmp/foo"x',
        "/tmp/foo$(id)",
        "/tmp/foo;id",
        "/tmp/foo`id`",
        "/tmp/../etc",
        "/tmp/foo/../x",
        "relative",
        "/tmp/foo/",
        "",
        "/tmp/foo$HOME",
        "/tmp/foo'x'",
    ):
        with pytest.raises(ValidationError):
            validate_dest_home(bad)


def test_ops_agent_option_is_exact_absolute_form():
    for mode in ("read-only", "act", "act-gate"):
        opt = ops_agent_option(DEST, mode)
        assert opt == f'restrict,command="{DEST}/.local/bin/ops-agent {mode}"'
        assert not is_bare_ops_option(opt)
    assert is_bare_ops_option('restrict,command="ops-agent read-only"')
    with pytest.raises(ValidationError):
        ops_agent_option(DEST, "other")
    with pytest.raises(ValidationError):
        ops_agent_option("/tmp/foo/../x", "act")


def test_ak_pattern_accepts_only_the_absolute_allow_list():
    key = "A" * 60
    pat = re.compile(meshplan.AK_PATTERN)
    for mode, purpose in (("read-only", "ops-read"), ("act-gate", "ops-act"), ("act", "ops-act")):
        line = f"{ops_agent_option(DEST, mode)} ssh-ed25519 {key} sshush:host-a:{purpose}"
        assert pat.fullmatch(line), (mode, purpose)
    rejected = [
        f'restrict,command="ops-agent read-only" ssh-ed25519 {key} sshush:host-a:ops-read',
        f'restrict,command="ops-agent act" ssh-ed25519 {key} sshush:host-a:ops-act',
        f'{ops_agent_option(DEST, "read-only")} ssh-ed25519 {key} sshush:host-a:ops-act',
        f'restrict,command="{DEST}/.local/bin/ops-agent act; id" ssh-ed25519 {key} sshush:host-a:ops-act',
        f'restrict,command="{DEST}/.local/bin/ops-agent other" ssh-ed25519 {key} sshush:host-a:ops-act',
        f'restrict,command="/bin/sh" ssh-ed25519 {key} sshush:host-a:ops-read',
    ]
    for line in rejected:
        assert not pat.fullmatch(line), line
    # The ERE character class cannot exclude '..' as a component; generation and the remote
    # script still refuse it.
    from sshush.mesh.opsagent import option_has_dotdot
    dotted = 'restrict,command="/tmp/foo/../.local/bin/ops-agent act" ssh-ed25519 ' + key + ' sshush:host-a:ops-act'
    assert option_has_dotdot(dotted)


def test_block_lines_writes_absolute_paths_and_refuses_unsafe_homes(ops_ready):
    backend, _runs, dest_home = ops_ready
    lines = block_lines(backend, "host-a", dest_home=dest_home)
    by_tag = {line.split()[-1].split(":")[-1]: line for line in lines}
    assert by_tag["ops-read"].startswith(ops_agent_option(dest_home, "read-only") + " ")
    assert by_tag["ops-act"].startswith(ops_agent_option(dest_home, "act-gate") + " ")
    assert 'command="ops-agent ' not in "\n".join(lines)
    assert by_tag["ops-models"].startswith(
        'restrict,port-forwarding,permitopen="127.0.0.1:11434",permitopen="127.0.0.1:1234",command="/usr/bin/false" ',
    )
    for bad in ("/tmp/foo bar", "/tmp/foo$(id)", "/tmp/foo;id", "/tmp/../etc", "/tmp/foo/../x"):
        with pytest.raises(ValidationError):
            block_lines(backend, "host-a", dest_home=bad)
    with pytest.raises(ValidationError):
        block_lines(backend, "host-a")  # dest home is required once Ops keys exist


def test_remote_script_rejects_dotdot_and_bare_name(tmp_path, ops_ready):
    backend, _runs, dest_home = ops_ready
    lines = block_lines(backend, "host-a", dest_home=dest_home)
    ak = tmp_path / "remote" / "authorized_keys"
    ak.parent.mkdir()
    ak.write_text("ssh-ed25519 " + "C" * 68 + " bot@box\n")
    key = "A" * 60

    def script(rows: list[str]) -> subprocess.CompletedProcess[str]:
        data = "MODE install\nSOURCE host-a\n" + "".join(r + "\n" for r in rows) + "END\n"
        return subprocess.run(
            ["/bin/sh", "-c", meshplan.REMOTE_BLOCK_SCRIPT], input=data, text=True, capture_output=True,
            env=dict(os.environ, SSHUSH_AK_FILE=str(ak)), check=False,
        )

    ok = script(lines)
    assert ok.returncode == 0, ok.stderr
    installed = ak.read_text()
    for bad in (
        f'restrict,command="ops-agent read-only" ssh-ed25519 {key} sshush:host-a:ops-read',
        f'restrict,command="/tmp/foo/../.local/bin/ops-agent act" ssh-ed25519 {key} sshush:host-a:ops-act',
    ):
        refused = script([bad])
        assert refused.returncode == 2 and "bad key line" in refused.stderr, (bad, refused.stderr)
        assert ak.read_text() == installed


def test_inspect_ops_agent_checks_presence_mode_owner_and_writability(tmp_path):
    home = tmp_path / "dhome"
    home.mkdir(mode=0o700)
    dest = str(home.resolve())
    present, warning = inspect_ops_agent(dest)
    assert present is False and "not present" in warning
    agent = home / ".local" / "bin" / "ops-agent"
    agent.parent.mkdir(parents=True)
    agent.write_text("#!/bin/sh\nexit 0\n")
    agent.chmod(0o644)
    present, warning = inspect_ops_agent(dest)
    assert present is False and "not executable" in warning
    agent.chmod(0o755)
    present, warning = inspect_ops_agent(dest)
    assert present is True and warning == ""
    agent.chmod(0o775)
    present, warning = inspect_ops_agent(dest)
    assert present is False and "writable" in warning
    agent.chmod(0o755)
    agent.unlink()
    agent.mkdir()
    present, warning = inspect_ops_agent(dest)
    assert present is False


def test_migration_rewrites_bare_111_block_byte_identical_outside_and_undo_restores(ops_ready):
    backend, _runs, dest_home = ops_ready
    other = "# keep me\nrestrict ssh-ed25519 AAAAoutside sshush-outside\n"
    key = "A" * 60
    bare_block = (
        f'restrict,command="ops-agent read-only" ssh-ed25519 {key} sshush:host-a:ops-read\n'
        f'restrict,command="ops-agent act-gate" ssh-ed25519 {key} sshush:host-a:ops-act\n'
        f'restrict,port-forwarding,permitopen="127.0.0.1:11434",permitopen="127.0.0.1:1234",'
        f'command="/usr/bin/false" ssh-ed25519 {key} sshush:host-a:ops-models\n'
    )
    old = other + begin_mark("host-a") + "\n" + bare_block + end_mark("host-a") + "\n"
    new_lines = block_lines(backend, "host-a", dest_home=dest_home)
    rewritten = merge_block(old, "host-a", new_lines)
    assert strip_block(rewritten, "host-a") == strip_block(old, "host-a") == other
    assert ops_agent_option(dest_home, "read-only") in rewritten
    assert ops_agent_option(dest_home, "act-gate") in rewritten
    assert 'command="ops-agent ' not in rewritten
    restored = merge_block(rewritten, "host-a", [ln for ln in bare_block.splitlines() if ln])
    # Undo of just the managed lines returns the 1.1.1 block; bytes outside stay identical.
    assert strip_block(restored, "host-a") == other
    assert 'command="ops-agent read-only"' in restored
    assert 'command="ops-agent act-gate"' in restored


def test_ops_act_already_set_is_noop_json_unless_remote_is_bare(ops_ready, capsys, monkeypatch):
    backend, runs, dest_home = ops_ready
    gate = ops_agent_option(dest_home, "act-gate")
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act-gate", "--json"],
        capsys,
    )
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["schema"] == "sshush-ops-act/1" and doc["status"] == "done"
    assert doc["noop"] is True and "change_id" not in doc
    assert doc["current"] == gate and doc["new"] == gate
    assert "agent_present" in doc
    assert not runs
    # Same persisted command, but the remote still has the 1.1.1 bare name: this is a migration, not a no-op.
    bare_option = 'restrict,command="ops-agent act-gate"'
    bare = bare_option + " ssh-ed25519 " + "A" * 60 + " sshush:host-a:ops-act"
    marked = meshplan.begin_mark("host-a") + "\n" + bare + "\n" + meshplan.end_mark("host-a") + "\n"

    def migrating(*_a, **_k):
        return dest_home, False, "", marked

    monkeypatch.setattr(opsact, "_dest_context", migrating)
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act-gate", "--json"],
        capsys,
    )
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["status"] == "preview" and doc.get("noop") is not True
    assert "change_id" not in doc
    assert doc["current"] == bare_option and doc["new"] == gate


def test_ops_act_json_reports_agent_present_and_leaks_nothing(ops_ready, capsys, tmp_path):
    from tests.test_110_ops_centre import ensure_planted_pem
    ensure_planted_pem()
    backend, _runs, dest_home = ops_ready
    root = backend.paths.root
    (root / "settings.json").write_text(json.dumps({"note": PLANTED["api"], "token": PLANTED["token"]}))
    rc, out, err = _run(
        ["--state", str(root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"], capsys,
    )
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["agent_present"] is False  # fixture home has no agent unless the test created one
    assert doc["new"] == ops_agent_option(dest_home, "act")
    assert doc["current"] == ops_agent_option(dest_home, "act-gate")
    blob = str(meshplan.active_key(backend, "ops-act")["public_text"]).split()[1]
    private = str(meshplan.active_key(backend, "ops-act")["private_path"])
    for text in (out, err):
        assert blob not in text and "ssh-ed25519" not in text and private not in text
        for marker in PLANTED_MARKERS:
            assert marker not in text
        for value in PLANTED.values():
            assert value not in text


def test_no_literal_home_in_shipped_sources():
    root = Path(__file__).resolve().parents[1]
    shipped = list((root / "src").rglob("*.py")) + list((root / "paste-blocks").glob("*"))
    banned = ("/Users/grokbot", "/Users/david", str(Path.home()))
    for path in shipped:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in banned:
            assert token not in text, path
