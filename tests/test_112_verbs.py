"""1.1.1: keys retire, keys copy-public, n_keys, and privacy of the new verbs.

These tests are new (test_112_*). Existing 1.1.0 tests are not edited except version literals.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sshush.backend import Backend
from sshush.mesh.gate import confirmation_for
from sshush.mesh.meshplan import retired_keys
from tests.test_110_ops_centre import PLANTED, _no_planted, _run, _seeded

ROOT = Path(__file__).resolve().parents[1]
OPS_CORE_060 = Path("/Users/Shared/GrokProjects/ops-centre/s16-sshush-keys-0.6.0/dist/ops_core-0.6.0-py3-none-any.whl")


def _fp(backend: Backend, purpose: str) -> tuple[dict[str, Any], str]:
    row = next(k for k in backend.inventory.list_user_keys() if k["purpose"] == purpose)
    return row, str(row["fingerprint"])


def _install_job(backend: Backend, key: dict[str, Any], dst: str = "host-b") -> None:
    backend.jobs.create_job(
        action="authkeys.block",
        status="succeeded",
        payload={"dst_name": dst, "mode": "install", "key_ids": [key["id"]]},
        approval_id=None,
    )


# ------------------------------------------------------------------ retire -----
def test_retire_preview_without_confirm_is_exit_3(tmp_path, capsys):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    _row, fp = _fp(backend, "gh-main")
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "retire", fp], capsys)
    assert rc == 3, (out, err)
    assert fp in out and "gh-main" in out and "APPROVE RETIRE " + fp in out
    assert "Preview only" in err
    assert retired_keys(backend.paths.root) == set()
    _no_planted(out, err)


def test_retire_json_preview_and_done_and_undo(tmp_path, capsys):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    private = Path(row["private_path"])
    assert private.is_file()
    before = private.read_bytes()
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "retire", fp, "--json"], capsys)
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["schema"] == "sshush-keys-retire/1"
    assert doc["fingerprint"] == fp and doc["purpose"] == "gh-main"
    assert doc["status"] == "preview" and doc["phrase"] == "APPROVE RETIRE " + fp
    assert "key" not in out.lower() or "public" not in json.dumps(doc)
    assert str(row["public_text"]).split()[1] not in out
    assert str(row["private_path"]) not in out + err
    phrase = doc["phrase"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "retire", fp, "--json", "--confirm", phrase], capsys,
    )
    assert rc == 0, (out, err)
    done = json.loads(out)
    assert done["status"] == "done" and done["change_id"].startswith("chg_")
    assert done["fingerprint"] == fp and "phrase" not in done
    assert row["id"] in retired_keys(backend.paths.root)
    assert private.is_file() and private.read_bytes() == before
    cid = done["change_id"]
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "undo", "apply", cid, "--confirm", f"APPROVE UNDO {cid}"], capsys,
    )
    assert rc == 0, (out, err)
    assert row["id"] not in retired_keys(backend.paths.root)
    assert private.is_file() and private.read_bytes() == before


def test_retire_wrong_phrase_and_unknown_and_already_and_last_installed(tmp_path, capsys):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "retire", fp, "--confirm", "WRONG"], capsys,
    )
    assert rc == 1 and ("nothing was changed" in err.lower() or "does not match" in err)
    assert retired_keys(backend.paths.root) == set()
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "retire", "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
         "--json"], capsys,
    )
    assert rc == 1
    doc = json.loads(out)
    assert doc["status"] == "refused" and doc["schema"] == "sshush-keys-retire/1"
    assert "unknown" in err.lower()
    # retire once, then refuse already retired
    phrase = confirmation_for({"action": "key.retire", "fingerprint": fp})
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "retire", fp, "--confirm", phrase], capsys,
    )
    assert rc == 0, err
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "retire", fp, "--json", "--confirm", phrase], capsys,
    )
    assert rc == 1 and json.loads(out)["status"] == "refused"
    assert "already retired" in err
    # only active installed key for a purpose
    backend.generate_key("mesh-admin", "m", passphrase=None, confirm_empty=True)
    admin, afp = _fp(backend, "mesh-admin")
    _install_job(backend, admin)
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "retire", afp, "--json"], capsys)
    assert rc == 1 and json.loads(out)["status"] == "refused"
    assert "mesh rekey" in err and "nothing was changed" in err.lower()
    assert admin["id"] not in retired_keys(backend.paths.root)


# ------------------------------------------------------------ copy-public -----
def test_copy_public_preview_and_copy_without_key_text(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    captured: dict[str, str] = {}

    def fake_copy(text: str) -> bool:
        captured["text"] = text
        return True

    monkeypatch.setattr("sshush.ui.tools06.copy_public_text", fake_copy)
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "copy-public", fp, "--json"], capsys)
    assert rc == 0, (out, err)
    doc = json.loads(out)
    assert doc["schema"] == "sshush-keys-copy/1"
    assert doc["fingerprint"] == fp and doc["purpose"] == "gh-main"
    assert doc["copied"] is False and doc["status"] == "preview"
    assert doc["phrase"] == "APPROVE COPY PUBLIC " + fp
    assert captured == {}
    blob = str(row["public_text"]).split()[1]
    assert blob not in out and str(row["private_path"]) not in out + err
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "copy-public", fp, "--json", "--confirm", doc["phrase"]],
        capsys,
    )
    assert rc == 0, (out, err)
    done = json.loads(out)
    assert done["copied"] is True and done["fingerprint"] == fp and done["purpose"] == "gh-main"
    assert blob not in out and str(row["public_text"]) not in out
    assert captured["text"].strip() == str(row["public_text"]).strip()
    assert captured["text"].startswith("ssh-")


def test_copy_public_never_opens_private_key(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    private = Path(row["private_path"]).resolve()
    planted = private.parent / "planted-private"
    planted.write_bytes(PLANTED["pem"].encode())
    planted.chmod(0o600)
    opened: list[str] = []
    real_open = open

    def spy(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        opened.append(str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy)
    monkeypatch.setattr("sshush.ui.tools06.copy_public_text", lambda _t: True)
    phrase = confirmation_for({"action": "key.copy_public", "fingerprint": fp})
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "copy-public", fp, "--json", "--confirm", phrase], capsys,
    )
    assert rc == 0, (out, err)
    resolved = {str(Path(p).resolve()) if Path(p).exists() else p for p in opened}
    assert str(private) not in resolved and str(planted.resolve()) not in resolved
    assert PLANTED["pem"] not in out + err
    _no_planted(out, err)


def test_copy_public_fails_without_clipboard_and_never_prints(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    monkeypatch.setattr("sshush.ui.tools06.copy_public_text", lambda _t: False)
    phrase = confirmation_for({"action": "key.copy_public", "fingerprint": fp})
    rc, out, err = _run(
        ["--state", str(backend.paths.root), "keys", "copy-public", fp, "--json", "--confirm", phrase], capsys,
    )
    assert rc == 1 and json.loads(out)["copied"] is False and json.loads(out)["status"] == "refused"
    assert "clipboard" in err.lower() and "nothing was printed" in err.lower()
    assert str(row["public_text"]).split()[1] not in out + err


def test_copy_public_text_pbcopy_then_osc52(tmp_path, monkeypatch, capsys):
    from sshush.ui.tools06 import copy_public_text

    pb = tmp_path / "pbcopy"
    dest = tmp_path / "clip"
    pb.write_text(f"#!/bin/sh\ncat > \"{dest}\"\n")
    pb.chmod(0o755)
    monkeypatch.setattr("shutil.which", lambda name: str(pb) if name == "pbcopy" else None)
    assert copy_public_text("ssh-ed25519 AAAApublicOnly comment") is True
    assert dest.read_text() == "ssh-ed25519 AAAApublicOnly comment"
    out = capsys.readouterr()
    assert out.out == "" and "AAAA" not in out.err
    # no pbcopy: OSC 52 to a fake tty, never stdout
    tty = tmp_path / "tty"
    tty.write_text("")
    monkeypatch.setattr("shutil.which", lambda _name: None)
    real_open = open

    def fake_open(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if str(path) == "/dev/tty":
            return real_open(tty, *args, **kwargs)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    assert copy_public_text("ssh-ed25519 AAAApublicOnly comment") is True
    data = tty.read_bytes()
    assert data.startswith(b"\x1b]52;c;") and data.endswith(b"\x07")
    out = capsys.readouterr()
    assert out.out == ""
    # neither works
    def fail_open(path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if str(path) == "/dev/tty":
            raise OSError("no tty")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fail_open)
    assert copy_public_text("ssh-ed25519 AAAApublicOnly comment") is False


# -------------------------------------------------------------------- n_keys -----
def test_n_keys_is_additive_and_counts_retired(tmp_path, capsys):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    backend.generate_key("mesh-admin", "m", passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    phrase = confirmation_for({"action": "key.retire", "fingerprint": fp})
    assert _run(["--state", str(backend.paths.root), "keys", "retire", fp, "--confirm", phrase], capsys)[0] == 0
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "--json"], capsys)
    assert rc == 0, err
    doc = json.loads(out)
    assert list(doc) == ["schema", "app", "version", "checked_at", "keys", "n_keys"]
    assert doc["schema"] == "sshush-keys/1"
    assert doc["n_keys"] == len(doc["keys"]) == 2
    assert isinstance(doc["n_keys"], int) and not isinstance(doc["n_keys"], bool)
    from sshush.opscentre import keysmeta

    for item in doc["keys"]:
        assert tuple(item) == keysmeta.FIELDS
    retired = next(k for k in doc["keys"] if k["fingerprint"] == fp)
    assert retired["retired"] is True


@pytest.mark.skipif(not OPS_CORE_060.is_file(), reason="ops-core 0.6.0 compatibility wheel is not in this checkout")
def test_ops_core_060_validator_accepts_with_and_without_n_keys(tmp_path, capsys):
    """The Ops Centre 0.6.0 consumer treats n_keys as optional and must still validate."""
    import subprocess
    import sys
    import textwrap

    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", "c", passphrase=None, confirm_empty=True)
    rc, out, err = _run(["--state", str(backend.paths.root), "keys", "--json"], capsys)
    assert rc == 0, err
    modern = json.loads(out)
    legacy = dict(modern)
    legacy.pop("n_keys")
    assert OPS_CORE_060.is_file(), OPS_CORE_060
    venv = tmp_path / "ops-core-060"
    # Isolated interpreter with the 0.6.0 wheel; jsonschema comes from this test env (no network).
    subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(venv)], check=True)
    pip = venv / "bin" / "pip"
    subprocess.run(
        [str(pip), "install", "--quiet", "--no-index", "--no-deps", "--force-reinstall", str(OPS_CORE_060)],
        check=True, timeout=120,
    )
    probe = venv / "probe.py"
    probe.write_text(textwrap.dedent("""\
        import json, sys
        from ops_core import validate_keys
        from ops_core.keys import keys_errors
        modern, legacy = json.loads(sys.argv[1]), json.loads(sys.argv[2])
        assert keys_errors(modern) == ""
        assert keys_errors(legacy) == ""
        assert validate_keys(modern)["state"] == "ok"
        assert validate_keys(legacy)["state"] == "ok"
        bad = dict(modern, n_keys="2")
        assert keys_errors(bad)
        mismatch = dict(modern, n_keys=modern["n_keys"] + 1)
        assert keys_errors(mismatch)
        print("ok")
        """))
    done = subprocess.run(
        [str(venv / "bin" / "python"), str(probe), json.dumps(modern), json.dumps(legacy)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", (done.stdout, done.stderr)


# --------------------------------------------------------------- leak scan -----
def test_new_verbs_do_not_leak_planted_secrets(tmp_path, capsys, monkeypatch):
    backend = _seeded(tmp_path)
    backend.generate_key("gh-main", PLANTED["api"], passphrase=None, confirm_empty=True)
    row, fp = _fp(backend, "gh-main")
    monkeypatch.setattr("sshush.ui.tools06.copy_public_text", lambda _t: True)
    texts: list[str] = []
    for argv in (
        ["keys", "--json"],
        ["keys", "retire", fp],
        ["keys", "retire", fp, "--json"],
        ["keys", "copy-public", fp],
        ["keys", "copy-public", fp, "--json"],
        ["keys", "copy-public", fp, "--json", "--confirm",
         confirmation_for({"action": "key.copy_public", "fingerprint": fp})],
        ["keys", "retire", fp, "--json", "--confirm",
         confirmation_for({"action": "key.retire", "fingerprint": fp})],
    ):
        rc, out, err = _run(["--state", str(backend.paths.root), *argv], capsys)
        texts.extend((out, err))
        _no_planted(out, err)
        assert PLANTED["url"] not in out + err
        assert str(row["private_path"]) not in out + err
        if "copy-public" in argv or argv[:2] == ["keys", "--json"]:
            assert str(row["public_text"]).split()[1] not in out + err
    # state JSON must not grow planted PEM / url
    for path in backend.paths.root.rglob("*.json"):
        body = path.read_text(encoding="utf-8")
        assert PLANTED["pem"] not in body and PLANTED["url"] not in body and PLANTED["token"] not in body
