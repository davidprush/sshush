"""0.6 end to end against a disposable sshd on a local address (Host-R runs this).

Bootstrap install of the sshush block with an existing key, a matrix check that
then succeeds with the new mesh-admin key, a changed host key rejected, block
removal, and an rsync assignment run with --backup-dir and revert. The fixture
sshd points authorized_keys and SSHUSH_AK_FILE at temp files, and the test
refuses to run unless it can prove the redirect works, so the account's real
~/.ssh is never written.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from sshush.backend import Backend
from sshush.mesh import fleet, meshplan, shellenv, syncjobs
from sshush.mesh.common import write_json
from sshush.mesh.gate import approve, confirmation_for
from tests.sshd_fixture import Sshd, local_address, sshd_binary

pytestmark = pytest.mark.skipif(not sshd_binary(), reason="sshd is not available")


def _good_rsync() -> str:
    for cand in ("/opt/homebrew/bin/rsync", "/usr/local/bin/rsync", shutil.which("rsync") or ""):
        if cand and os.access(cand, os.X_OK):
            out = subprocess.run([cand, "--version"], capture_output=True, text=True).stdout
            from sshush.ops.sync import rsync_capability

            if rsync_capability(out)["supported"]:
                return cand
    return ""


def _setup(tmp_path: Path):
    backend = Backend(tmp_path / "state", demo=False)
    target = local_address(backend)
    if target is None:
        pytest.skip("no bindable non-loopback IPv4 interface")
    index, iface, cidr, address = target
    backend.enable_discovered(index, f"APPROVE {iface} {cidr}")
    boot = tmp_path / "boot" / "id_mesh"
    boot.parent.mkdir()
    subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(boot)])
    root = tmp_path / "sshd"
    root.mkdir()
    rsync = _good_rsync()
    path_env = (str(Path(rsync).parent) + ":" if rsync else "") + "/usr/bin:/bin:/usr/sbin:/sbin"
    ak = root / "authorized_keys"
    extra = f"SetEnv SSHUSH_AK_FILE={ak} PATH={path_env}\n"
    server = Sshd(root, address, [" ".join(Path(str(boot) + ".pub").read_text().split()[:2])], extra=extra).start()
    # Prove the redirect before anything writes: the session must see SSHUSH_AK_FILE.
    probe = subprocess.run(
        ["ssh", "-F", "/dev/null", "-i", str(boot), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=no", "-o", f"UserKnownHostsFile={tmp_path / 'probe_kh'}", "-p", str(server.port),
         address, "printenv SSHUSH_AK_FILE"], capture_output=True, text=True, timeout=20, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)})
    if probe.stdout.strip() != str(ak):
        server.stop()
        pytest.skip("fixture sshd does not pass SetEnv; refusing to risk the real authorized_keys")
    local = backend.add_device(display="Host-A", origin_value="local", user=os.environ.get("USER") or "botuser",
                               endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}])
    import getpass

    remote = backend.add_device(display="Host-B", origin_value="remote", user=getpass.getuser(),
                                endpoints=[{"host": address, "port": server.port, "family_preference": "ipv4", "interface_preference": ""}])
    write_json(fleet.mesh_path(backend.paths.root), {"version": 1, "this": "host-a", "devices": {
        "host-a": {"device_id": local["id"], "role": "full", "seeded": True, "lan_endpoint_id": local["endpoints"][0]["id"], "tb_endpoint_id": ""},
        "host-b": {"device_id": remote["id"], "role": "full", "seeded": True, "lan_endpoint_id": remote["endpoints"][0]["id"], "tb_endpoint_id": ""},
    }})
    for purpose in meshplan.PURPOSES:
        backend.generate_key(purpose, f"sshush-host-a-{purpose}", passphrase=None, confirm_empty=True)
    payload, text, previews = meshplan.pin_plan(backend, {"host-b": server.public})
    assert previews, text
    approve(backend, payload, text, confirmation_for(payload))
    results = meshplan.apply_pins(backend, previews)
    assert all("succeeded" in r for r in results), results
    return backend, server, boot, ak, rsync, root


def test_bootstrap_install_matrix_hostkey_change_and_remove(tmp_path):
    backend, server, boot, ak, _rsync, root = _setup(tmp_path)
    try:
        original = ak.read_text()
        payload, text = meshplan.block_plan(backend, "host-b", mode="install", bootstrap_key=str(boot))
        assert confirmation_for(payload).startswith("APPROVE KEYS host-b ")
        approve(backend, payload, text, confirmation_for(payload))
        job = meshplan.run_block(backend, payload)
        assert job["status"] == "succeeded" and job["error_message"].startswith("changed "), job
        body = ak.read_text()
        assert body.startswith(original) and "# >>> sshush:host-a >>>" in body
        assert list(root.glob("authorized_keys.sshush-bak.*"))
        # The new mesh-admin key now logs in: the matrix row from this Mac passes.
        mp, mtext, preview = meshplan.matrix_preview(backend)
        assert mp is not None and "host-a->host-b lan" in mtext
        approve(backend, mp, mtext, confirmation_for(mp))
        check = backend.run_directed_check(preview, preview.confirmation)
        assert check["status"] == "succeeded", check
        # Same install again changes nothing.
        payload2, text2 = meshplan.block_plan(backend, "host-b", mode="install")
        job2 = meshplan.run_block(backend, payload2)
        assert job2["status"] == "succeeded" and job2["error_message"] == "unchanged"
        # A changed host key is rejected.
        server.stop()
        server = Sshd(root, server.address, [], host_key=root / "hostkey-new", extra=server.extra)
        server.ak.write_text(body)
        server.start()
        mp, mtext, preview = meshplan.matrix_preview(backend)
        bad = backend.run_directed_check(preview, preview.confirmation)
        assert bad["status"] != "succeeded"
    finally:
        server.stop()


def test_remove_block_restores_file(tmp_path):
    backend, server, boot, ak, _rsync, _root = _setup(tmp_path)
    try:
        original = ak.read_text()
        payload, text = meshplan.block_plan(backend, "host-b", mode="install", bootstrap_key=str(boot))
        assert meshplan.run_block(backend, payload)["status"] == "succeeded"
        payload, text = meshplan.block_plan(backend, "host-b", mode="remove")
        assert confirmation_for(payload).startswith("APPROVE KEYS host-b ")
        job = meshplan.run_block(backend, payload)
        assert job["status"] == "succeeded", job
        assert ak.read_text() == original
    finally:
        server.stop()


def test_shellenv_check_over_ssh(tmp_path):
    if not Path("/bin/zsh").exists():
        pytest.skip("restore-path needs /bin/zsh on the target")
    backend, server, boot, _ak, _rsync, _root = _setup(tmp_path)
    try:
        payload, _text = meshplan.block_plan(backend, "host-b", mode="install", bootstrap_key=str(boot))
        assert meshplan.run_block(backend, payload)["status"] == "succeeded"
        payload, text = shellenv.remote_preview(backend, "host-b", "check")
        assert confirmation_for(payload) == "APPROVE SHELLENV host-b"
        code, out = shellenv.run_remote(backend, payload)
        assert code in (0, 1) and ("PATH" in out or "backup" in out.lower()), out[-500:]
    finally:
        server.stop()


def test_sync_assignment_run_backup_and_revert(tmp_path, monkeypatch):
    backend, server, boot, _ak, rsync, _root = _setup(tmp_path)
    try:
        if not rsync:
            pytest.skip("rsync >= 3.2 is not installed (brew install rsync)")
        monkeypatch.setenv("SSHUSH_RSYNC", rsync)
        payload, _text = meshplan.block_plan(backend, "host-b", mode="install", bootstrap_key=str(boot))
        assert meshplan.run_block(backend, payload)["status"] == "succeeded"
        src = tmp_path / "src-docs"
        dst = tmp_path / "dst-docs"
        src.mkdir()
        (src / "a.txt").write_text("one\n")
        (src / "keep.txt").write_text("keep\n")
        (src / ".env").write_text("SECRET=1\n")
        plan = syncjobs.assign_plan(backend, {"id": "docs", "source": "host-a", "members": ["host-b"],
                                              "local_path": str(src), "remote_path": str(dst)})
        from sshush.mesh import changeset

        changeset.apply_plan(backend.paths.root, plan, plan.payload())
        preview = syncjobs.run_preview(backend, "docs", "host-b")
        assert preview.payload["backup_dir"].startswith(".sshush-versions/run-")
        job = backend.run_foreground(preview, preview.confirmation)
        assert job["status"] == "succeeded", job
        syncjobs.record_run(backend, "docs", "host-b", preview, job)
        assert (dst / "a.txt").read_text() == "one\n" and not (dst / ".env").exists()
        first_state = {p.name: p.read_text() for p in dst.iterdir() if p.is_file()}
        (src / "a.txt").write_text("two\n")
        (src / "new.txt").write_text("new\n")
        # rsync -a (no --checksum) skips a same-size file when mtime is unchanged;
        # Linux runners often have one-second mtime resolution.
        later = time.time() + 2
        os.utime(src / "a.txt", (later, later))
        preview2 = syncjobs.run_preview(backend, "docs", "host-b")
        job2 = backend.run_foreground(preview2, preview2.confirmation)
        assert job2["status"] == "succeeded", job2
        run2 = syncjobs.record_run(backend, "docs", "host-b", preview2, job2)
        assert (dst / "a.txt").read_text() == "two\n" and run2["created"] == ["new.txt"]
        rp, rtext = syncjobs.revert_preview(backend, run2["run_id"])
        assert confirmation_for(rp) == "APPROVE REVERT " + run2["run_id"]
        approve(backend, rp, rtext, confirmation_for(rp))
        rev = syncjobs.run_revert(backend, rp)
        assert rev["status"] == "succeeded", rev
        assert {p.name: p.read_text() for p in dst.iterdir() if p.is_file()} == first_state
    finally:
        server.stop()
