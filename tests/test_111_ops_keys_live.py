"""1.1.0 (Ops Centre S4): the restricted Ops keys against a disposable loopback sshd (127.0.0.1), isolated HOME.

The fixture sshd reads a temp authorized_keys holding exactly the lines SSHush generates. ``ops-agent`` on the
session PATH is a stand-in with the ops-agent 0.1.2 forced-command contract (``read-only`` runs only sample/health,
``act-gate`` refuses with exit 3), so no real agent probe or model port is contacted. The client side uses the
``sshush mesh config`` fragment as written, with ``-p`` for the fixture port only.

Set ``SSHUSH_LIVE_LOG=<file>`` to record each command, its exit code and a short result line (evidence).
"""

from __future__ import annotations

import getpass
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from sshush import cli
from sshush.backend import Backend
from sshush.keys import parse_public_key
from sshush.mesh import changeset, meshplan
from sshush.mesh.common import write_json
from tests.sshd_fixture import Sshd, sshd_binary

pytestmark = pytest.mark.skipif(not sshd_binary() or not Path("/usr/bin/ssh").exists(), reason="sshd is not available")

OPS_CONFIRM = "APPROVE NEW KEYS ops-read,ops-act,ops-models"
STAND_IN = '''#!{python}
# Test stand-in for the ops-agent 0.1.2 forced-command contract. Not the real agent.
import json, os, shlex, sys
ALLOWED = {{("sample",), ("sample", "--json"), ("health",), ("health", "--json")}}
args = sys.argv[1:]
if args == ["act-gate"]:
    print("ops-agent act: refused.", file=sys.stderr)
    sys.exit(3)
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


def _log(line: str) -> None:
    target = os.environ.get("SSHUSH_LIVE_LOG")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")


def _listening(user: str) -> set[str]:
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"
    done = subprocess.run([lsof, "-nP", "-a", "-u", user, "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True,
                          check=False, timeout=20)
    return {" ".join(line.split()[i] for i in (0, 8)) for line in done.stdout.splitlines()[1:] if len(line.split()) > 8}


class _Echo:
    """A loopback echo listener standing in for a model port (never Ollama)."""

    def __init__(self, port: int) -> None:
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(4)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = conn.recv(64)
                conn.sendall(b"echo:" + data)

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def live(tmp_path, capsys):
    user = getpass.getuser()
    listening_before = _listening(user)
    backend = Backend(tmp_path / "state", demo=False)
    home = (tmp_path / "home").resolve()
    home.mkdir(mode=0o700, exist_ok=True)
    home.chmod(0o700)
    agent = home / ".local" / "bin" / "ops-agent"
    agent.parent.mkdir(parents=True)
    agent.write_text(STAND_IN.format(python=sys.executable))
    agent.chmod(0o755)
    dest_home = str(home)
    local = backend.add_device(display="Host-A", origin_value="local", user=user,
                               endpoints=[{"host": "127.0.0.1", "port": 22, "family_preference": "ipv4",
                                           "interface_preference": ""}])
    root = tmp_path / "sshd"
    root.mkdir()
    probe = Sshd(root, "127.0.0.1", [])  # allocates the port and host key
    remote = backend.add_device(display="Host-B", origin_value="remote", user=user,
                                endpoints=[{"host": "127.0.0.1", "port": probe.port, "family_preference": "ipv4",
                                            "interface_preference": ""}])
    write_json(backend.paths.root / "mesh.json", {"version": 1, "this": "host-a", "devices": {
        "host-a": {"device_id": local["id"], "role": "full", "seeded": True,
                   "lan_endpoint_id": local["endpoints"][0]["id"], "tb_endpoint_id": ""},
        "host-b": {"device_id": remote["id"], "role": "full", "seeded": True,
                   "lan_endpoint_id": remote["endpoints"][0]["id"], "tb_endpoint_id": ""},
    }})
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    rc = cli.main(["--state", str(backend.paths.root), "mesh", "ops-keys", "--confirm", OPS_CONFIRM])
    capsys.readouterr()
    assert rc == 0
    lines = meshplan.block_lines(backend, "host-a", dest_home=dest_home)
    extra = f"SetEnv HOME={dest_home} PATH=/usr/bin:/bin:/usr/sbin:/sbin\n"
    server = Sshd(root, "127.0.0.1", lines, host_key=probe.host_key, extra=extra)
    server.port = probe.port
    server.start()
    parsed = parse_public_key(server.public)
    ep = remote["endpoints"][0]
    backend.inventory.write_identity(device_id=remote["id"], endpoint_id=ep["id"], address="127.0.0.1",
                                     port=probe.port, public_key=parsed.text, fingerprint=parsed.fingerprint,
                                     approval_id="test")
    backend.refresh_known_hosts()
    plan = meshplan.fragment_plan(backend)
    changeset.apply_plan(backend.paths.root, plan, plan.payload())
    frag = meshplan.fragment_path(backend)
    short = Path(tempfile.mkdtemp(prefix="sshush-s4-", dir="/tmp"))
    ctx = {"backend": backend, "server": server, "frag": frag, "port": probe.port, "tmp": tmp_path, "short": short,
           "user": user, "env": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": dest_home},
           "listening_before": listening_before}
    _log(f"# live Ops-key test: sshd 127.0.0.1:{probe.port}, fragment {frag.name}, "
         f"{len(lines)} authorized_keys lines (3 mesh + 3 ops)")
    try:
        yield ctx
    finally:
        server.stop()
        shutil.rmtree(short, ignore_errors=True)


def _ssh(ctx, alias: str, *args: str, opts: tuple[str, ...] = (), config: Path | None = None, stdin: bytes = b"",
         env: dict[str, str] | None = None, label: str = "") -> subprocess.CompletedProcess[bytes]:
    argv = ["/usr/bin/ssh", "-F", str(config or ctx["frag"]), "-p", str(ctx["port"]), *opts, alias, *args]
    done = subprocess.run(argv, input=stdin, capture_output=True, timeout=30, env=env or ctx["env"], check=False)
    err = done.stderr.decode("utf-8", "replace").strip().splitlines()
    shown = [a for a in (*opts, alias, *args)]
    _log(f"{label or 'ssh'}: ssh {' '.join(shown)} -> exit {done.returncode}; stdout {len(done.stdout)} bytes"
         f"{' ' + done.stdout.decode()[:40].strip() if done.stdout else ''}; stderr {(err[-1] if err else '')[:90]}")
    return done


def test_ops_read_runs_only_sample_and_health(live):
    for cmd in (("health", "--json"), ("health",), ("sample",), ("sample", "--json")):
        done = _ssh(live, "host-b-ops-read", *cmd, label="ops-read allowed")
        assert done.returncode == 0 and b'"stand_in"' in done.stdout, done.stderr
    for cmd in (("id",), ("sample; id",), ("act", "--plan", "0" * 64, "--step", "1"), ("/bin/sh",), ("sample", "&&", "id")):
        done = _ssh(live, "host-b-ops-read", *cmd, label="ops-read refused")
        assert done.returncode == 3 and done.stdout == b"", (cmd, done.stderr)


def test_ops_read_refuses_scp_pty_and_forwarding(live):
    src = live["tmp"] / "payload.txt"
    src.write_text("x\n")
    target = live["tmp"] / "scp-target.txt"
    done = subprocess.run(["/usr/bin/scp", "-F", str(live["frag"]), "-P", str(live["port"]), str(src),
                           f"host-b-ops-read:{target}"], capture_output=True, timeout=30, env=live["env"], check=False)
    _log(f"ops-read refused: scp payload.txt host-b-ops-read:<tmp>/scp-target.txt -> exit {done.returncode}")
    assert done.returncode != 0 and not target.exists()
    done = subprocess.run(["/usr/bin/scp", "-F", str(live["frag"]), "-P", str(live["port"]),
                           f"host-b-ops-read:{src}", str(live["tmp"] / "scp-back.txt")],
                          capture_output=True, timeout=30, env=live["env"], check=False)
    _log(f"ops-read refused: scp host-b-ops-read:<tmp>/payload.txt . -> exit {done.returncode}")
    assert done.returncode != 0 and not (live["tmp"] / "scp-back.txt").exists()
    done = _ssh(live, "host-b-ops-read", "sample", opts=("-tt",), label="ops-read pty")
    assert b"PTY allocation request failed" in done.stderr
    done = _ssh(live, "host-b-ops-read", opts=("-W", f"127.0.0.1:{live['port']}"), label="ops-read forward -W")
    assert done.returncode != 0 and b"SSH-2.0" not in done.stdout
    assert b"prohibited" in done.stderr or b"open failed" in done.stderr
    done = _ssh(live, "host-b-ops-read", "sample", opts=("-o", "ExitOnForwardFailure=yes", "-R", "0:127.0.0.1:9"),
                label="ops-read remote forward -R")
    assert done.returncode != 0


def test_ops_act_refuses_everything(live):
    for cmd in (("sample",), ("health", "--json"), ("act", "--plan", "0" * 64, "--step", "1"), ("id",)):
        done = _ssh(live, "host-b-ops-act", *cmd, label="ops-act refused")
        assert done.returncode == 3 and done.stdout == b"", (cmd, done.stderr)
    done = _ssh(live, "host-b-ops-act", opts=("-W", f"127.0.0.1:{live['port']}"), label="ops-act forward -W")
    assert done.returncode != 0 and b"SSH-2.0" not in done.stdout


def test_ops_models_no_commands_only_two_loopback_ports(live):
    for cmd in (("id",), ("sample",), ("health", "--json")):
        done = _ssh(live, "host-b-ops-models", *cmd, label="ops-models command")
        assert done.returncode != 0 and done.stdout == b"", (cmd, done.stderr)
    for port in (live["port"], 22, 8080):
        done = _ssh(live, "host-b-ops-models", opts=("-W", f"127.0.0.1:{port}"), label="ops-models forward refused")
        assert done.returncode != 0 and b"SSH-2.0" not in done.stdout
        assert b"prohibited" in done.stderr or b"open failed" in done.stderr
    try:
        echo = _Echo(1234)
    except OSError:
        _log("ops-models allowed forward: 127.0.0.1:1234 busy here; not exercised (permitopen checked statically)")
        pytest.skip("127.0.0.1:1234 is in use on this machine")
    try:
        done = _ssh(live, "host-b-ops-models", opts=("-W", "127.0.0.1:1234"), stdin=b"ping\n",
                    label="ops-models allowed forward -W 127.0.0.1:1234 (echo stand-in)")
        assert done.stdout == b"echo:ping\n", done.stderr
    finally:
        echo.close()
    _log("ops-models 127.0.0.1:11434: permitted by its permitopen option (checked statically; not dialled, no Ollama)")


def test_identities_only_never_offers_mesh_or_agent_keys(live):
    backend = live["backend"]
    admin = meshplan.active_key(backend, "mesh-admin")
    ops_read = meshplan.active_key(backend, "ops-read")
    assert admin is not None and ops_read is not None
    sock = live["short"] / "agent.sock"
    agent = subprocess.Popen(["/usr/bin/ssh-agent", "-D", "-a", str(sock)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if sock.exists():
                break
            time.sleep(0.1)
        env = dict(live["env"], SSH_AUTH_SOCK=str(sock))
        subprocess.run(["/usr/bin/ssh-add", "-q", str(admin["private_path"])], env=env, check=True, timeout=20,
                       capture_output=True)
        # The agent holds the unrestricted mesh-admin key; the Ops alias still offers only its own key.
        done = _ssh(live, "host-b-ops-read", "id", opts=("-v",), env=env, label="ops-read alias, agent holds mesh-admin")
        assert done.returncode == 3 and done.stdout == b""
        offered = [ln for ln in done.stderr.decode("utf-8", "replace").splitlines() if "Offering public key" in ln]
        assert offered and all(ops_read["fingerprint"] in ln for ln in offered), offered
        assert not any(admin["fingerprint"] in ln for ln in offered)
        # Point the same stanza at a key that is not authorized: nothing else is tried, login fails.
        stray = live["tmp"] / "stray" / "id_stray"
        stray.parent.mkdir(mode=0o700)
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(stray)], check=True)
        text = live["frag"].read_text().replace(str(ops_read["private_path"]), str(stray))
        bad = live["short"] / "stray.conf"
        bad.write_text(text)
        done = _ssh(live, "host-b-ops-read", "id", config=bad, env=env, label="ops-read alias, wrong key + agent")
        assert done.returncode == 255 and b"Permission denied" in done.stderr and done.stdout == b""
        # Control: without IdentitiesOnly / IdentityAgent none the agent's mesh-admin key would get a shell.
        loose = live["short"] / "loose.conf"
        loose.write_text(text.replace("  IdentitiesOnly yes\n", "").replace("  IdentityAgent none\n", ""))
        done = _ssh(live, "host-b-ops-read", "id", "-un", config=loose, env=env,
                    label="control: same alias without IdentitiesOnly")
        assert done.returncode == 0 and done.stdout.strip() == live["user"].encode()
    finally:
        agent.terminate()
        agent.wait(timeout=10)


def test_modes_and_no_listening_socket_by_sshush(live):
    backend = live["backend"]
    keys_dir = backend.paths.keys_dir
    assert keys_dir.stat().st_mode & 0o777 == 0o700
    for purpose in meshplan.ALL_PURPOSES:
        key = meshplan.active_key(backend, purpose)
        assert key is not None
        assert Path(str(key["private_path"])).stat().st_mode & 0o777 == 0o600
    frag = live["frag"]
    assert frag.stat().st_mode & 0o777 == 0o600 and frag.parent.stat().st_mode & 0o777 == 0o700
    assert backend.paths.known_hosts.stat().st_mode & 0o777 == 0o600
    assert backend.paths.root.stat().st_mode & 0o777 == 0o700
    _log(f"modes: keys dir {oct(keys_dir.stat().st_mode & 0o777)}, 6 private keys 0o600, fragment 0o600 in 0o700, "
         f"known_hosts 0o600, state root 0o700")
    env = dict(os.environ, SSHUSH_OPS_HOST="botmachine")
    proc = subprocess.Popen([sys.executable, "-m", "sshush", "--state", str(backend.paths.root), "health", "--json"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    now = _listening(live["user"])
    proc.communicate(timeout=20)
    new = {entry for entry in now - live["listening_before"] if not entry.endswith(f":{live['port']}")}
    assert not [e for e in new if "python" in e.lower() or "sshush" in e.lower()], new
    _log(f"listening sockets opened during the test besides the fixture sshd: {sorted(new) or 'none'}")
