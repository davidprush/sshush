"""1.1.2: loopback sshd proof that absolute ~/.local/bin/ops-agent works under sshd's minimal PATH.

Isolated 0700 HOME. Stub ops-agent lives only in that HOME. Never touches the real ~/.ssh or ~/.local/bin.
"""
from __future__ import annotations

import getpass
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from sshush import cli
from sshush.backend import Backend
from sshush.mesh import changeset, fleet, meshplan, opsact
from sshush.mesh.common import write_json
from sshush.mesh.gate import approve, confirmation_for
from sshush.mesh.meshplan import strip_block
from sshush.mesh.opsagent import ops_agent_option
from tests.sshd_fixture import Sshd, local_address, sshd_binary
from tests.test_110_ops_centre import OPS_CONFIRM, _run

pytestmark = pytest.mark.skipif(not sshd_binary() or not Path("/usr/bin/ssh").exists(), reason="sshd is not available")

MIN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
STAND_IN = '''#!{python}
# Test stand-in: records the forced mode and never executes SSH_ORIGINAL_COMMAND.
import os, sys
log = os.environ.get("SSHUSH_ACT_LOG")
mode = sys.argv[1] if sys.argv[1:] else ""
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("forced=" + mode + " orig=" + (os.environ.get("SSH_ORIGINAL_COMMAND") or "") + "\\n")
if mode == "act-gate":
    print("ops-agent act: refused.", file=sys.stderr)
    sys.exit(3)
if mode == "act":
    print("ops-agent act: received, not executed")
    sys.exit(0)
if mode == "read-only":
    print('{{ "stand_in": "read-only" }}')
    sys.exit(0)
sys.exit(2)
'''


def _bindable():
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
        return "127.0.0.1", True
    except OSError:
        return None, False


@pytest.fixture
def live(tmp_path, capsys):
    user = getpass.getuser()
    home = (tmp_path / "home").resolve()
    home.mkdir(mode=0o700, exist_ok=True)
    home.chmod(0o700)
    agent = home / ".local" / "bin" / "ops-agent"
    agent.parent.mkdir(parents=True)
    agent.write_text(STAND_IN.format(python=sys.executable))
    agent.chmod(0o755)
    # No per-user zshenv in this HOME, so a login shell cannot prepend a wider PATH.
    assert not (home / ".zshenv").exists()
    backend = Backend(tmp_path / "state", demo=False)
    address, loopback = _bindable()
    if loopback:
        try:
            from sshush.discover import discover_host
            found = discover_host()
            lo = next((i, p) for i, p in enumerate(found.prefixes) if str(p.cidr) == "127.0.0.0/8")
            backend.enable_discovered(lo[0], f"APPROVE {lo[1].interface} {lo[1].cidr}")
        except Exception:
            loopback = False
    if not loopback:
        target = local_address(backend)
        if target is None:
            pytest.skip("no bindable address for a scratch sshd")
        index, iface, cidr, address = target
        backend.enable_discovered(index, f"APPROVE {iface} {cidr}")
    boot = tmp_path / "boot" / "id_mesh"
    boot.parent.mkdir()
    subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(boot)])
    root = tmp_path / "sshd"
    root.mkdir()
    ak = root / "authorized_keys"
    act_log = tmp_path / "act.log"
    extra = (
        f"SetEnv SSHUSH_AK_FILE={ak} HOME={home} PATH={MIN_PATH} SSHUSH_ACT_LOG={act_log}\n"
    )
    server = Sshd(root, address, [" ".join(Path(str(boot) + ".pub").read_text().split()[:2])], extra=extra).start()
    env = {"PATH": MIN_PATH, "HOME": str(home)}
    probe = subprocess.run(
        ["ssh", "-F", "/dev/null", "-i", str(boot), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={tmp_path / 'probe_kh'}",
         "-p", str(server.port), address, "printenv HOME; printenv SSHUSH_AK_FILE; printenv PATH"],
        capture_output=True, text=True, timeout=20, env=env,
    )
    got = [ln.strip() for ln in probe.stdout.splitlines()]
    if len(got) < 3 or got[0] != str(home) or got[1] != str(ak) or got[2] != MIN_PATH:
        server.stop()
        pytest.skip(
            f"fixture sshd does not pass SetEnv HOME/PATH/SSHUSH_AK_FILE (got {got!r}); "
            "refusing to risk the real authorized_keys or real ~/.local/bin"
        )
    local = backend.add_device(
        display="Host-A", origin_value="local", user=user,
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="Host-B", origin_value="remote", user=user,
        endpoints=[{"host": address, "port": server.port, "family_preference": "ipv4", "interface_preference": ""}],
    )
    write_json(fleet.mesh_path(backend.paths.root), {"version": 1, "this": "host-a", "devices": {
        "host-a": {"device_id": local["id"], "role": "full", "seeded": True,
                   "lan_endpoint_id": local["endpoints"][0]["id"], "tb_endpoint_id": ""},
        "host-b": {"device_id": remote["id"], "role": "full", "seeded": True,
                   "lan_endpoint_id": remote["endpoints"][0]["id"], "tb_endpoint_id": ""},
    }})
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    assert cli.main(["--state", str(backend.paths.root), "mesh", "ops-keys", "--confirm", OPS_CONFIRM]) == 0
    payload, text, previews = meshplan.pin_plan(backend, {"host-b": server.public})
    assert previews, text
    approve(backend, payload, text, confirmation_for(payload))
    assert all("succeeded" in r for r in meshplan.apply_pins(backend, previews))
    capsys.readouterr()
    try:
        yield {
            "backend": backend, "server": server, "boot": boot, "ak": ak, "address": address,
            "home": home, "act_log": act_log, "tmp": tmp_path, "user": user, "env": env,
        }
    finally:
        server.stop()


def _ssh(ctx, alias: str, *args: str, opts: tuple[str, ...] = (), config=None):
    argv = ["/usr/bin/ssh", "-F", str(config or ctx["frag"]), "-p", str(ctx["server"].port), *opts, alias, *args]
    return subprocess.run(argv, capture_output=True, timeout=30, env=ctx["env"], check=False)


def test_absolute_ops_agent_resolves_under_minimal_path_and_bare_name_does_not(live, capsys):
    ctx = live
    backend, boot, ak, home = ctx["backend"], ctx["boot"], ctx["ak"], ctx["home"]
    dest_home = str(home)
    payload, _text = meshplan.block_plan(
        backend, "host-b", mode="install", bootstrap_key=str(boot), dest_home=dest_home, agent_present=True,
    )
    assert payload["dest_home"] == dest_home and payload["agent_present"] is True
    job = meshplan.run_block(backend, payload)
    assert job["status"] == "succeeded", job
    body = ak.read_text()
    assert ops_agent_option(dest_home, "read-only") in body
    assert ops_agent_option(dest_home, "act-gate") in body
    assert 'command="ops-agent ' not in body
    plan = meshplan.fragment_plan(backend)
    changeset.apply_plan(backend.paths.root, plan, plan.payload())
    ctx["frag"] = meshplan.fragment_path(backend)

    ctx["act_log"].write_text("")
    read = _ssh(ctx, "host-b-ops-read", "sample")
    assert read.returncode == 0 and b"stand_in" in read.stdout, read.stderr
    gated = _ssh(ctx, "host-b-ops-act", "id")
    assert gated.returncode == 3, gated.stderr
    assert b"ops-agent act: refused" in gated.stderr
    log = ctx["act_log"].read_text()
    assert "forced=read-only" in log and "forced=act-gate" in log

    # Switch to act; the stub must receive exactly that mode.
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"],
        capsys,
    )
    assert rc == 0, (out, err)
    preview = json.loads(out)
    assert preview["new"] == ops_agent_option(dest_home, "act")
    assert preview["agent_present"] is True
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act",
         "--json", "--confirm", preview["phrase"], "--bootstrap-key", str(boot)], capsys,
    )
    assert rc == 0, (out, err)
    assert ops_agent_option(dest_home, "act") in ak.read_text()
    ctx["act_log"].write_text("")
    acted = _ssh(ctx, "host-b-ops-act", "id")
    assert acted.returncode == 0, acted.stderr
    assert b"ops-agent act: received, not executed" in acted.stdout
    assert b"uid=" not in acted.stdout
    assert "forced=act" in ctx["act_log"].read_text() and "orig=id" in ctx["act_log"].read_text()

    sh = _ssh(ctx, "host-b-ops-act", "/bin/sh", "-c", "id")
    assert b"uid=" not in sh.stdout
    pty = _ssh(ctx, "host-b-ops-act", "id", opts=("-tt",))
    assert b"PTY allocation request failed" in pty.stderr or pty.returncode != 0
    fwd = _ssh(ctx, "host-b-ops-act", opts=("-W", f"127.0.0.1:{ctx['server'].port}"))
    assert fwd.returncode != 0 and b"SSH-2.0" not in fwd.stdout

    # The 1.1.1 bare-name line fails the same probe: command not found under the minimal PATH.
    bare_line = None
    new_rows = []
    for line in ak.read_text().splitlines():
        if line.endswith(":ops-read") and 'command="' in line:
            blob_and_rest = line.split(" ssh-ed25519 ", 1)[1]
            bare_line = f'restrict,command="ops-agent read-only" ssh-ed25519 {blob_and_rest}'
            new_rows.append(bare_line)
        else:
            new_rows.append(line)
    assert bare_line is not None
    ak.write_text("".join(r + "\n" for r in new_rows))
    missing = _ssh(ctx, "host-b-ops-read", "sample")
    err = missing.stderr.decode("utf-8", "replace").lower()
    assert missing.returncode != 0
    assert b"stand_in" not in missing.stdout
    assert "command not found" in err or "not found" in err or "no such file" in err


def test_ops_act_real_cli_migrates_bare_remote_line_when_persisted_command_is_act(live, capsys):
    """Round 3: persisted ``act`` + a 1.1.1 bare-name remote line is a migration on the REAL CLI path.

    No ``_dest_context`` (or ``block_plan``) stub: the destination probe runs over ssh to the scratch sshd.
    """
    assert opsact._dest_context.__module__ == "sshush.mesh.opsact"
    assert opsact.block_plan is meshplan.block_plan
    ctx = live
    backend, boot, ak, home = ctx["backend"], ctx["boot"], ctx["ak"], ctx["home"]
    root = backend.paths.root
    dest_home = str(home)
    act_opt = ops_agent_option(dest_home, "act")
    bare_act = 'restrict,command="ops-agent act"'
    # 1.1.1 state: the persisted ops-act command for host-b is already act.
    state = meshplan.ops_act_state_path(root)
    state.parent.mkdir(parents=True, exist_ok=True)
    write_json(state, {"commands": {"host-b": "act"}})
    state.chmod(0o600)
    foreign = "# keep-me\nrestrict ssh-ed25519 AAAAoutside sshush-outside\n"
    ak.write_text(foreign + ak.read_text())
    payload, _text = meshplan.block_plan(
        backend, "host-b", mode="install", bootstrap_key=str(boot), dest_home=dest_home, agent_present=True,
    )
    assert meshplan.run_block(backend, payload)["status"] == "succeeded"
    assert act_opt in ak.read_text()
    plan = meshplan.fragment_plan(backend)
    changeset.apply_plan(root, plan, plan.payload())
    ctx["frag"] = meshplan.fragment_path(backend)
    # Put the destination back into its 1.1.1 shape: bare names on the two Ops lines, everything else identical.
    absolute = ak.read_text()
    bare_body = absolute.replace(act_opt, bare_act).replace(
        ops_agent_option(dest_home, "read-only"), 'restrict,command="ops-agent read-only"')
    assert bare_body != absolute and 'command="ops-agent act"' in bare_body
    ak.write_text(bare_body)
    before = ak.read_text()
    broken = _ssh(ctx, "host-b-ops-act", "id")  # the 1.1.1 failure mode under the minimal PATH
    assert broken.returncode != 0 and b"uid=" not in broken.stdout
    assert b"not found" in broken.stderr.lower()

    argv = ["--state", str(root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"]
    # 1. Preview: a migration, not a no-op; nothing on the destination changes.
    rc, out, err = _run(argv, capsys)
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["status"] == "preview" and doc.get("noop") is not True and "change_id" not in doc, doc
    assert doc["current"] == bare_act and doc["new"] == act_opt and doc["agent_present"] is True
    assert ak.read_text() == before
    # 2. Typed approval: a wrong phrase is refused and changes nothing.
    rc, out, err = _run([*argv, "--confirm", "APPROVE OPS-ACT wrong"], capsys)
    assert rc != 0 and ak.read_text() == before, (out, err)
    # 3. The exact phrase rewrites the ops-act line to the absolute form and records a change.
    rc, out, err = _run([*argv, "--confirm", doc["phrase"]], capsys)
    assert rc == 0, (out, err)
    done = json.loads(out)
    assert done["status"] == "done" and done.get("noop") is not True and done["change_id"].startswith("chg_"), done
    change_id = done["change_id"]
    body = ak.read_text()
    assert act_opt in body and 'command="ops-agent ' not in body
    assert body.startswith(foreign)
    assert strip_block(body, "host-a") == strip_block(before, "host-a"), "bytes outside the block must not move"
    assert list(ak.parent.glob("authorized_keys.sshush-bak.*"))
    record = changeset.load_change(root, change_id)
    assert record["kind"] == "ops.act" and record["undone"] is False
    ctx["act_log"].write_text("")
    acted = _ssh(ctx, "host-b-ops-act", "id")
    assert acted.returncode == 0, acted.stderr
    assert b"ops-agent act: received, not executed" in acted.stdout and b"uid=" not in acted.stdout
    assert "forced=act" in ctx["act_log"].read_text()
    # 4. Run it again: now genuinely already set, so it is a no-op and writes nothing.
    rc, out, err = _run(argv, capsys)
    assert rc == 0, (out, err)
    again = json.loads(out)
    assert again["status"] == "done" and again["noop"] is True and "change_id" not in again, again
    assert again["current"] == act_opt and again["new"] == act_opt
    assert ak.read_text() == body
    # 5. Undo works on the recorded change (the persisted command is still act, so the line stays absolute).
    rc, out, err = _run(
        ["--state", str(root), "undo", "apply", change_id, "--confirm", f"APPROVE UNDO {change_id}"], capsys,
    )
    assert rc == 0, (out, err)
    assert changeset.load_change(root, change_id)["undone"] is True
    assert act_opt in ak.read_text() and 'command="ops-agent ' not in ak.read_text()
    rc, out, err = _run(argv, capsys)
    assert rc == 0 and json.loads(out)["noop"] is True, (out, err)
