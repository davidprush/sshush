"""1.1.1: mesh ops-act against a disposable scratch sshd. Isolated HOME. Never touches real ~/.ssh.

Prefers loopback (127.0.0.1). If policy/pin cannot allow loopback, falls back to a bindable local IPv4 on this
machine (same as tests/test_060_mesh_sshd.py). SetEnv SSHUSH_AK_FILE is proven before any write.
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
from sshush.mesh import fleet, meshplan
from sshush.mesh.common import write_json
from sshush.mesh.gate import confirmation_for
from sshush.mesh.opsagent import ops_agent_option
from tests.sshd_fixture import Sshd, local_address, sshd_binary
from tests.test_110_ops_centre import OPS_CONFIRM, _run

pytestmark = pytest.mark.skipif(not sshd_binary() or not Path("/usr/bin/ssh").exists(), reason="sshd is not available")

STAND_IN = '''#!{python}
# Test stand-in for ops-agent 0.1.2 plus the 1.1.1 ``act`` forced command. Not the real agent.
import json, os, shlex, sys
ALLOWED = {{("sample",), ("sample", "--json"), ("health",), ("health", "--json")}}
args = sys.argv[1:]
log = os.environ.get("SSHUSH_ACT_LOG")
def _log(line: str) -> None:
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(line + "\\n")
if args == ["act-gate"]:
    _log("forced=act-gate orig=" + (os.environ.get("SSH_ORIGINAL_COMMAND") or ""))
    print("ops-agent act: refused.", file=sys.stderr)
    sys.exit(3)
if args == ["act"]:
    # Receive the forced command; never execute SSH_ORIGINAL_COMMAND.
    _log("forced=act orig=" + (os.environ.get("SSH_ORIGINAL_COMMAND") or ""))
    print("ops-agent act: received, not executed")
    sys.exit(0)
if args == ["read-only"]:
    try:
        words = tuple(shlex.split(os.environ.get("SSH_ORIGINAL_COMMAND") or ""))
    except ValueError:
        words = ()
    if words[:1] == ("ops-agent",):
        words = words[1:]
    if words not in ALLOWED:
        print("ops-agent read-only: refused. This key runs only 'sample' and 'health'.", file=sys.stderr)
        sys.exit(3)
    print(json.dumps({{"stand_in": words[0]}}))
    sys.exit(0)
sys.exit(2)
'''


def _bindable():
    """Prefer 127.0.0.1; fall back to a local non-loopback IPv4 on this machine."""
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
        return "127.0.0.1", True
    except OSError:
        return None, False


def _setup_live(tmp_path: Path):
    user = getpass.getuser()
    home = (tmp_path / "home").resolve()
    home.mkdir(mode=0o700, exist_ok=True)
    home.chmod(0o700)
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
    agent = home / ".local" / "bin" / "ops-agent"
    agent.parent.mkdir(parents=True)
    agent.write_text(STAND_IN.format(python=sys.executable))
    agent.chmod(0o755)
    act_log = tmp_path / "act.log"
    path_env = "/usr/bin:/bin:/usr/sbin:/sbin"
    extra = f"SetEnv SSHUSH_AK_FILE={ak} HOME={home} PATH={path_env} SSHUSH_ACT_LOG={act_log}\n"
    server = Sshd(root, address, [" ".join(Path(str(boot) + ".pub").read_text().split()[:2])], extra=extra).start()
    probe = subprocess.run(
        ["ssh", "-F", "/dev/null", "-i", str(boot), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={tmp_path / 'probe_kh'}",
         "-p", str(server.port), address, "printenv SSHUSH_AK_FILE; printenv HOME"],
        capture_output=True, text=True, timeout=20,
        env={"PATH": path_env, "HOME": str(home)},
    )
    got = [ln.strip() for ln in probe.stdout.splitlines()]
    if len(got) < 2 or got[0] != str(ak) or got[1] != str(home):
        server.stop()
        pytest.skip("fixture sshd does not pass SetEnv HOME/SSHUSH_AK_FILE; refusing to risk the real authorized_keys")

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
    from sshush.mesh.gate import approve
    approve(backend, payload, text, confirmation_for(payload))
    assert all("succeeded" in r for r in meshplan.apply_pins(backend, previews))
    return {
        "backend": backend, "server": server, "boot": boot, "ak": ak, "address": address,
        "home": home, "act_log": act_log, "loopback": address == "127.0.0.1",
        "tmp": tmp_path, "user": user,
    }


@pytest.fixture
def live(tmp_path, capsys):
    ctx = _setup_live(tmp_path)
    capsys.readouterr()
    try:
        yield ctx
    finally:
        ctx["server"].stop()


def _ssh(ctx, alias: str, *args: str, opts: tuple[str, ...] = (), config: Path | None = None):
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(ctx["home"])}
    argv = ["/usr/bin/ssh", "-F", str(config or ctx["frag"]), "-p", str(ctx["server"].port), *opts, alias, *args]
    return subprocess.run(argv, capture_output=True, timeout=30, env=env, check=False)


def test_ops_act_rewrites_only_the_ops_act_line_and_act_receives_forced_command(live, capsys):
    ctx = live
    backend, server, boot, ak = ctx["backend"], ctx["server"], ctx["boot"], ctx["ak"]
    # A foreign line must survive byte for byte.
    foreign = "# keep-me\nrestrict ssh-ed25519 AAAAoutside sshush-outside\n"
    original_boot = ak.read_text()
    ak.write_text(foreign + original_boot)
    payload, text = meshplan.block_plan(backend, "host-b", mode="install", bootstrap_key=str(boot))
    job = meshplan.run_block(backend, payload)
    assert job["status"] == "succeeded", job
    after_install = ak.read_text()
    assert after_install.startswith(foreign)
    assert ops_agent_option(str(ctx["home"]), "act-gate") in after_install
    assert "# >>> sshush:host-a >>>" in after_install
    # Preview then apply act.
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act", "--json"],
        capsys,
    )
    assert rc == 0, (out, err)
    preview = json.loads(out)
    assert preview["status"] == "preview" and preview["new"] == ops_agent_option(str(ctx["home"]), "act")
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act",
         "--json", "--confirm", preview["phrase"], "--bootstrap-key", str(boot)],
        capsys,
    )
    assert rc == 0, (out, err)
    done = json.loads(out)
    assert done["status"] == "done" and done["change_id"].startswith("chg_")
    body = ak.read_text()
    assert body.startswith(foreign), "every other line must stay byte for byte"
    assert ops_agent_option(str(ctx["home"]), "act") in body and ops_agent_option(str(ctx["home"]), "act-gate") not in [
        line for line in body.splitlines() if line.endswith(":ops-act")
    ]
    assert list(ak.parent.glob("authorized_keys.sshush-bak.*"))
    # Client fragment so we can ssh as host-b-ops-act.
    plan = meshplan.fragment_plan(backend)
    from sshush.mesh import changeset
    changeset.apply_plan(backend.paths.root, plan, plan.payload())
    frag = meshplan.fragment_path(backend)
    ctx["frag"] = frag
    ctx["act_log"].write_text("")
    # Forced command received; original command is not executed.
    done_ssh = _ssh(ctx, "host-b-ops-act", "id")
    assert done_ssh.returncode == 0, done_ssh.stderr
    assert b"ops-agent act: received, not executed" in done_ssh.stdout
    assert b"uid=" not in done_ssh.stdout
    log = ctx["act_log"].read_text()
    assert "forced=act" in log and "orig=id" in log
    # Raw shell / pty / forwarding still fail under restrict.
    sh = _ssh(ctx, "host-b-ops-act", "/bin/sh", "-c", "id")
    assert b"uid=" not in sh.stdout
    pty = _ssh(ctx, "host-b-ops-act", "id", opts=("-tt",))
    assert b"PTY allocation request failed" in pty.stderr or pty.returncode != 0
    fwd = _ssh(ctx, "host-b-ops-act", opts=("-W", f"127.0.0.1:{server.port}"))
    assert fwd.returncode != 0 and b"SSH-2.0" not in fwd.stdout
    # Switch back to act-gate: everything is refused with exit 3.
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act-gate", "--json"],
        capsys,
    )
    phrase = json.loads(out)["phrase"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "mesh", "ops-act", "--to", "host-b", "--command", "act-gate",
         "--json", "--confirm", phrase], capsys,
    )
    assert rc == 0, (out, err)
    assert ops_agent_option(str(ctx["home"]), "act-gate") in ak.read_text()
    gated = _ssh(ctx, "host-b-ops-act", "id")
    assert gated.returncode == 3, gated.stderr
    assert b"ops-agent act: refused" in gated.stderr
    # Undo restores act (previous line).
    # The second change is the act-gate one; undo the first change after the second would conflict.
    # Undo act-gate first? The first change's after-hash no longer matches (act-gate overwrote JSON and remote).
    # Just assert authkeys install after undo of the latest change returns to act, then we already tested act-gate.
    latest = json.loads(out)["change_id"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "undo", "apply", latest, "--confirm", f"APPROVE UNDO {latest}"], capsys,
    )
    assert rc == 0, (out, err)
    assert ops_agent_option(str(ctx["home"]), "act") in ak.read_text()
