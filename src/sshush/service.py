"""Local job service. Unix socket, peer-credential check, versioned frames.

The socket does not widen authority: the worker rebuilds commands and rechecks
policy. A dead pid is never signalled unless its command line is this service.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from sshush.errors import CapabilityError, SSHushError
from sshush.executors import ExecContext, execute
from sshush.jobs import JobStore, is_success
from sshush.paths import StatePaths, open_state
from sshush.storage import Inventory

PROTOCOL = 1
MAX_FRAME = 1_048_576
_RELEASE_ACTIONS = frozenset(
    {
        "dns.pin",
        "ssh.enroll",
        "ssh.connect_check",
        "ssh.fetch_pubkey",
        "authkeys.local",
        "authkeys.remote",
        "marker",
    }
)


def peer_uid(conn: socket.socket) -> int:
    if sys.platform.startswith("linux"):
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return int(uid)
    if sys.platform == "darwin":
        # xucred: version, uid, ngroups, pad, 16 groups. Not executed on macOS in this environment.
        raw = conn.getsockopt(0, 1, 4 + 4 + 2 + 2 + 16 * 4)
        _version, uid = struct.unpack("II", raw[:8])
        return int(uid)
    raise CapabilityError("peercred_unsupported", "refusing IPC without peer credentials")


def send_frame(conn: socket.socket, payload: dict[str, Any]) -> None:
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_FRAME:
        raise SSHushError("frame_too_large", "IPC frame is too large")
    conn.sendall(struct.pack("!I", len(data)) + data)


def recv_frame(conn: socket.socket) -> dict[str, Any]:
    header = _recvall(conn, 4)
    size = struct.unpack("!I", header)[0]
    if size <= 0 or size > MAX_FRAME:
        raise SSHushError("bad_frame", "IPC frame size is rejected")
    body = json.loads(_recvall(conn, size).decode("utf-8"))
    if not isinstance(body, dict):
        raise SSHushError("bad_frame", "IPC frame is not an object")
    return body


def _recvall(conn: socket.socket, size: int) -> bytes:
    chunks = b""
    while len(chunks) < size:
        part = conn.recv(size - len(chunks))
        if not part:
            raise SSHushError("socket_closed", "IPC socket closed")
        chunks += part
    return chunks


def service_env(paths: StatePaths) -> dict[str, str]:
    import sshush

    root = str(Path(sshush.__file__).resolve().parent.parent)
    env: dict[str, str] = {"PYTHONPATH": root, "PYTHONUNBUFFERED": "1"}
    for key in ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "TMPDIR", "TERM"):
        if key in os.environ:
            env[key] = os.environ[key]
    for key in ("SSHUSH_SSH_BIN", "SSHUSH_SSH_KEYGEN", "SSHUSH_SSH_KEYSCAN"):
        if key in os.environ:
            env[key] = os.environ[key]
    env["SSHUSH_STATE_DIR" if not paths.demo else "SSHUSH_DEMO_STATE_DIR"] = str(paths.root)
    return env


def pid_is_our_service(pid: int) -> bool:
    if pid <= 1:
        return False
    cmdline = Path(f"/proc/{pid}/cmdline")
    if cmdline.exists():
        try:
            text = cmdline.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
        except OSError:
            return False
        return "sshush" in text and "service" in text and "foreground" in text
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                check=False,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        text = proc.stdout
        return "sshush" in text and "service" in text and "foreground" in text
    return False


def _alive(pid: int) -> bool:
    """True while ``pid`` runs. 1.1.5 (D8): a service this process started and that has exited is reaped first, so
    a zombie (which still answers kill 0, but whose command line is gone) counts as stopped."""
    if pid <= 0:
        return False
    try:
        done, _status = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            return False
    except ChildProcessError:
        pass
    except OSError:
        pass
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_pid(paths: StatePaths) -> int | None:
    if not paths.pid_path.exists() or paths.pid_path.is_symlink():
        return None
    try:
        return int(paths.pid_path.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


class JobService:
    def __init__(self, paths: StatePaths) -> None:
        self.paths = paths
        self.jobs = JobStore(paths.jobs_db)
        self.inventory = Inventory(paths.inventory_db)
        self.stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._lock_fd: int | None = None
        self._cancels: list[threading.Event] = []
        self._cancel_guard = threading.Lock()

    def _acquire_lock(self) -> int:
        import fcntl

        path = self.paths.root / "service.instance.lock"
        if path.is_symlink():
            raise SSHushError("symlink_refused", "service lock is a symlink")
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            os.close(fd)
            raise SSHushError("already_running", "another service holds the instance lock") from exc
        return fd

    def _signal_workers(self) -> None:
        with self._cancel_guard:
            events = list(self._cancels)
        for event in events:
            event.set()

    def serve(self) -> None:
        self._lock_fd = self._acquire_lock()
        try:
            self._prepare_socket()
            # Only this instance may reconcile. A second start fails on the lock first.
            self.jobs.reconcile_running()
            from sshush.workflows import WorkflowEngine

            WorkflowEngine(self.paths.jobs_db).recover_expired()
            assert self._sock is not None
            worker = threading.Thread(target=self._worker, name="sshush-jobs", daemon=True)
            worker.start()
            self._sock.settimeout(0.5)
            while not self.stop_event.is_set():
                try:
                    conn, _addr = self._sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                threading.Thread(target=self._handle, args=(conn,), daemon=True).start()
            self._signal_workers()
            worker.join(timeout=5)
            self.jobs.reconcile_running()
            self._sock.close()
        finally:
            if self._lock_fd is not None:
                import fcntl

                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
                os.close(self._lock_fd)
                self._lock_fd = None
            self.paths.socket_path.unlink(missing_ok=True)
            if self.paths.pid_path.exists() and not self.paths.pid_path.is_symlink():
                self.paths.pid_path.unlink(missing_ok=True)

    def _prepare_socket(self) -> None:
        path = self.paths.socket_path
        if path.exists() or path.is_symlink():
            pid = read_pid(self.paths)
            if pid and _alive(pid) and not pid_is_our_service(pid):
                raise SSHushError("foreign_pid", "refusing to replace a socket owned by another process")
            if pid and _alive(pid) and pid_is_our_service(pid):
                raise SSHushError("already_running", "service is already running")
            path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        os.chmod(path, 0o600)
        sock.listen(8)
        if self.paths.pid_path.is_symlink():
            raise SSHushError("symlink_refused", "pid file is a symlink")
        self.paths.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        os.chmod(self.paths.pid_path, 0o600)
        self._sock = sock

    def _worker(self) -> None:
        while not self.stop_event.is_set():
            self._workflow_tick()
            job = self.jobs.claim_next()
            if job is None:
                self.stop_event.wait(0.2)
                continue
            action = str((job.get("payload") or {}).get("action") or job.get("action") or "")
            if action not in _RELEASE_ACTIONS:
                self.jobs.finish(
                    str(job["id"]),
                    "cancelled",
                    error_code="not_in_release",
                    error_message="that action is not in this reduced release",
                )
                continue
            cancel = threading.Event()
            with self._cancel_guard:
                self._cancels.append(cancel)
            ctx = ExecContext(
                paths=self.paths,
                inventory=self.inventory,
                jobs=self.jobs,
                cancel=cancel,
                job_id=str(job["id"]),
            )
            poller = threading.Thread(target=self._poll_cancel, args=(str(job["id"]), cancel), daemon=True)
            poller.start()
            try:
                self.jobs.tamper_guard(job)
                result = execute(ctx, job["payload"])
                status = str(result["status"])
                if is_success(status) and result.get("error_code"):
                    status = "failed"
                self.jobs.finish(
                    str(job["id"]),
                    status,
                    error_code=result.get("error_code"),
                    error_message=result.get("error_message"),
                )
            except Exception as exc:
                code = exc.code if isinstance(exc, SSHushError) else "worker_error"
                self.jobs.finish(str(job["id"]), "failed", error_code=code, error_message=str(exc)[:300])
            finally:
                cancel.set()
                with self._cancel_guard:
                    if cancel in self._cancels:
                        self._cancels.remove(cancel)

    def _workflow_tick(self) -> None:
        """Stored schedules and workflow runs are not advanced by this release."""
        return

    def _poll_cancel(self, job_id: str, cancel: threading.Event) -> None:
        while not cancel.is_set():
            if self.stop_event.is_set() or self.jobs.cancel_requested(job_id):
                cancel.set()
                return
            time.sleep(0.1)

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(30)  # a stalled client cannot hold a handler thread forever
            try:
                uid = peer_uid(conn)
            except Exception:
                return
            if uid != os.getuid():
                try:
                    send_frame(
                        conn,
                        {
                            "v": PROTOCOL,
                            "ok": False,
                            "error": {"code": "peer_rejected", "message": "socket peer uid rejected"},
                        },
                    )
                except Exception:
                    return
                return
            try:
                request = recv_frame(conn)
            except Exception:
                return
            response = self._dispatch(request)
            try:
                send_frame(conn, response)
            except Exception:
                return

    def _dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        if request.get("v") != PROTOCOL:
            return {
                "v": PROTOCOL,
                "id": request.get("id"),
                "ok": False,
                "error": {"code": "bad_version", "message": "unsupported protocol"},
            }
        op = request.get("op")
        body = request.get("body") or {}
        ident = request.get("id")
        try:
            if op == "ping":
                result: Any = {"pong": True, "version": PROTOCOL, "demo": self.paths.demo}
            elif op == "shutdown":
                self.stop_event.set()
                result = {"stopping": True}
            elif op == "job.list":
                result = {"jobs": self.jobs.list_jobs()}
            elif op == "job.get":
                result = {"job": self.jobs.get(str(body["id"]))}
            elif op == "job.cancel":
                result = {"job": self.jobs.request_cancel(str(body["id"]))}
            elif op == "service.info":
                result = {"demo": self.paths.demo, "pid": os.getpid(), "state": str(self.paths.root)}
            else:
                return {
                    "v": PROTOCOL,
                    "id": ident,
                    "ok": False,
                    "error": {"code": "unknown_op", "message": "unknown operation"},
                }
        except SSHushError as exc:
            return {"v": PROTOCOL, "id": ident, "ok": False, "error": exc.to_dict()}
        return {"v": PROTOCOL, "id": ident, "ok": True, "result": result, "error": None}


def rpc(paths: StatePaths, op: str, body: dict[str, Any] | None = None, timeout: float = 5) -> dict[str, Any]:
    request_id = os.urandom(8).hex()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(paths.socket_path))
        send_frame(sock, {"v": PROTOCOL, "id": request_id, "op": op, "body": body or {}})
        response = recv_frame(sock)
    except SSHushError:
        raise
    except Exception as exc:
        raise SSHushError("service_unavailable", "background service is not reachable") from exc
    finally:
        sock.close()
    if response.get("v") != PROTOCOL:
        raise SSHushError("bad_version", "service returned an unexpected protocol version")
    if not response.get("ok"):
        err = response.get("error") or {}
        raise SSHushError(str(err.get("code", "rpc")), str(err.get("message", "service error")))
    result = response.get("result")
    if not isinstance(result, dict):
        raise SSHushError("bad_frame", "service result is not an object")
    return result


def start_service(paths: StatePaths, *, wait: float = 5) -> dict[str, Any]:
    try:
        return rpc(paths, "ping", timeout=0.5)
    except SSHushError:
        pass
    log = paths.service_log.open("a", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "sshush",
            "service",
            "foreground",
            "--state",
            str(paths.root),
            *(["--demo"] if paths.demo else []),
        ],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=service_env(paths),
    )
    log.close()
    deadline = time.monotonic() + wait
    last = "service did not become ready"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SSHushError(
                "service_exited",
                f"service exited during start ({proc.returncode}). Log tail: {_log_tail(paths)}",
            )
        try:
            return rpc(paths, "ping", timeout=0.5)
        except SSHushError as exc:
            last = exc.message
            time.sleep(0.1)
    if pid_is_our_service(proc.pid):
        os.kill(proc.pid, 15)
    raise SSHushError("service_timeout", last)


def _log_tail(paths: StatePaths, lines: int = 8, limit: int = 1500) -> str:
    """Last lines of the service log. The service never logs passphrases or key material."""
    try:
        path = paths.service_log
        if path.is_symlink() or not path.is_file():
            return "(no service log)"
        text = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-lines:]
    except OSError:
        return "(service log unreadable)"
    tail = " | ".join(item.strip() for item in text if item.strip())
    return tail[-limit:] or "(service log empty)"


def stop_service(paths: StatePaths, *, wait: float = 5) -> dict[str, Any]:
    try:
        rpc(paths, "shutdown", timeout=1)
    except SSHushError:
        pass
    pid = read_pid(paths)
    if pid is None:
        paths.socket_path.unlink(missing_ok=True)
        return {"stopped": True, "signalled": False}
    # 1.1.5 (D8): the shutdown request usually ends the service at once; wait for that before asking whose pid it is,
    # so a service that has just exited is reported as stopped rather than "not this service".
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and _alive(pid):
        if pid_is_our_service(pid):
            break
        time.sleep(0.1)
    if not _alive(pid):
        paths.socket_path.unlink(missing_ok=True)
        return {"stopped": True, "signalled": False}
    if not pid_is_our_service(pid):
        # it may be exiting right now (its command line goes before the process does): give it a moment
        settle = time.monotonic() + 2
        while time.monotonic() < settle and _alive(pid):
            time.sleep(0.05)
        if not _alive(pid):
            paths.socket_path.unlink(missing_ok=True)
            return {"stopped": True, "signalled": False}
        return {
            "stopped": False,
            "signalled": False,
            "reason": "pid is not this service; it was not signalled",
        }
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.1)
    if _alive(pid) and pid_is_our_service(pid):
        os.kill(pid, 15)
        time.sleep(0.3)
    if _alive(pid) and pid_is_our_service(pid):
        os.kill(pid, 9)
    paths.socket_path.unlink(missing_ok=True)
    return {"stopped": True, "signalled": True}


def status_service(paths: StatePaths) -> dict[str, Any]:
    pid = read_pid(paths)
    try:
        info = rpc(paths, "service.info", timeout=0.5)
        return {"running": True, "pid": pid, "info": info}
    except SSHushError as exc:
        return {"running": False, "pid": pid, "error": exc.code}


def foreground(state: str, demo: bool) -> None:
    paths = open_state(Path(state), demo=demo)
    JobService(paths).serve()
