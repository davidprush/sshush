"""SSHush 1.1.2: absolute ``~/.local/bin/ops-agent`` path in Ops forced commands.

Forced commands run under ``PATH=/usr/bin:/bin:/usr/sbin:/sbin``, so the bare name ``ops-agent`` is not found.
The destination account's home is resolved on the destination at install/preview time (never the source home,
never a literal home in shipped code). ``ops-models`` already uses ``/usr/bin/false`` and is unchanged.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from sshush.errors import ValidationError

OPS_AGENT_MODES = ("read-only", "act", "act-gate")
OPS_AGENT_REL = ".local/bin/ops-agent"
# POSIX ERE + Python: safe absolute home, then /.local/bin/ops-agent <mode>.
# ``..`` is rejected separately (a character class would otherwise allow it as a component).
_HOME_ERE = r"/[A-Za-z0-9._/-]+"
_HOME_CHARS = re.compile(r"^(/[A-Za-z0-9._-]+)+$")
_UNSAFE = re.compile(r"[\s\"'$`;\\]")


def validate_dest_home(home: str) -> str:
    text = (home or "").strip()
    if not text.startswith("/") or text.endswith("/"):
        raise ValidationError("destination home must be an absolute path with no trailing slash; nothing was changed")
    if _UNSAFE.search(text) or not _HOME_CHARS.fullmatch(text) or ".." in text.split("/"):
        raise ValidationError(
            "destination home has unsafe characters (only [A-Za-z0-9._/-], no spaces, quotes, "
            "$, ;, backticks or ..); nothing was changed"
        )
    return text


def ops_agent_path(dest_home: str) -> str:
    return f"{validate_dest_home(dest_home)}/{OPS_AGENT_REL}"


def ops_agent_option(dest_home: str, mode: str) -> str:
    if mode not in OPS_AGENT_MODES:
        raise ValidationError(f"unknown ops-agent mode {mode!r}; nothing was changed")
    return f'restrict,command="{ops_agent_path(dest_home)} {mode}"'


def is_bare_ops_option(option: str) -> bool:
    return bool(re.fullmatch(r'restrict,command="ops-agent (read-only|act|act-gate)"', option.strip()))


def parse_ops_option(option: str) -> tuple[str, str] | None:
    """Return (absolute_agent_path, mode) for an allowed 1.1.2 option string."""
    m = re.fullmatch(
        r'restrict,command="(' + _HOME_ERE + r'/.local/bin/ops-agent) (read-only|act|act-gate)"',
        option.strip(),
    )
    if not m:
        return None
    path, mode = m.group(1), m.group(2)
    home = path[: -len("/" + OPS_AGENT_REL)]
    try:
        validate_dest_home(home)
    except ValidationError:
        return None
    if ".." in path:
        return None
    return path, mode


def inspect_ops_agent(dest_home: str) -> tuple[bool, str]:
    """Local check: present only if the agent exists, is a regular file or symlink to one,
    is executable, owned by this user, and is not group/world-writable."""
    path = Path(ops_agent_path(dest_home))
    warning = f"ops-agent is not present at {path}; the forced-command line will still be written"
    try:
        if path.is_symlink():
            if not path.exists() or not path.is_file():
                return False, warning + " (symlink does not resolve to a regular file)"
        elif not path.is_file():
            return False, warning
    except OSError:
        return False, warning
    try:
        st = path.stat()
    except OSError:
        return False, warning
    if not os.access(path, os.X_OK):
        return False, f"ops-agent at {path} is not executable; the forced-command line will still be written"
    if st.st_uid != os.getuid():
        return False, f"ops-agent at {path} is not owned by the destination user; the line will still be written"
    if st.st_mode & 0o022:
        return False, f"ops-agent at {path} is group or world writable; the line will still be written"
    return True, ""


def ops_ak_alternatives(key: str) -> list[str]:
    """POSIX ERE / Python alternatives for ops-read and ops-act lines (purpose-tagged)."""
    cmd = r"restrict,command=\"" + _HOME_ERE + r"/\.local/bin/ops-agent "
    return [
        cmd + r"read-only\" " + f"{key}ops-read",
        cmd + r"act-gate\" " + f"{key}ops-act",
        cmd + r"act\" " + f"{key}ops-act",
    ]


def option_has_dotdot(line: str) -> bool:
    m = re.search(r'command="([^"]+)"', line)
    return bool(m and ".." in m.group(1))


# Runs on the destination as /bin/sh -c (mesh-admin or bootstrap key, not an Ops forced command).
# Uses $HOME as the destination account sees it, then pwd -P. Reads SSHUSH_AK_FILE like the install script.
REMOTE_PROBE_SCRIPT = r"""set -eu
_gw_writable() {
  case $1 in 2|3|6|7) return 0 ;; *) return 1 ;; esac
}
home=$(cd "$HOME" && pwd -P)
printf 'HOME %s\n' "$home"
agent="$home/.local/bin/ops-agent"
present=no
if [ -f "$agent" ] && [ -x "$agent" ]; then
  # GNU stat -f is --file-system (not a format); try -c first, then BSD -f.
  owner=$(stat -c %u "$agent" 2>/dev/null || stat -f %u "$agent")
  perm=$(stat -c %a "$agent" 2>/dev/null || stat -f %Lp "$agent")
  me=$(id -u)
  w=${perm#"${perm%?}"}
  rest=${perm%?}
  g=${rest#"${rest%?}"}
  if [ "$owner" = "$me" ] && ! _gw_writable "$g" && ! _gw_writable "$w"; then
    present=yes
  fi
fi
printf 'AGENT %s\n' "$present"
ak="${SSHUSH_AK_FILE:-$HOME/.ssh/authorized_keys}"
printf 'AK %s\n' "$ak"
if [ -f "$ak" ]; then
  printf 'BEGIN_BLOCK\n'
  cat "$ak"
  printf 'END_BLOCK\n'
else
  printf 'BEGIN_BLOCK\nEND_BLOCK\n'
fi
"""
