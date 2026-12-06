"""Bounded metric parsers. Missing fields stay unknown. Nothing is invented."""

from __future__ import annotations

import re

LINUX_COMMANDS = ("cat /proc/loadavg", "cat /proc/meminfo", "df -P -k /", "cat /proc/net/dev")
DARWIN_COMMANDS = ("sysctl -n hw.ncpu vm.loadavg hw.memsize", "df -k /", "netstat -ib")
FIELDS = ("cpu_load_1m", "mem_used_mib", "mem_total_mib", "disk_used_pct", "net_rx_bytes", "net_tx_bytes")


def empty_sample(source: str, freshness: str, detail: str = "") -> dict[str, object]:
    sample: dict[str, object] = {key: None for key in FIELDS}
    sample["source"] = source
    sample["freshness"] = freshness
    sample["detail"] = detail
    return sample


def parse_linux(loadavg: str, meminfo: str, df_text: str, netdev: str) -> dict[str, object]:
    sample = empty_sample("measured", "fresh")
    load_parts = loadavg.split()
    if load_parts:
        sample["cpu_load_1m"] = _float(load_parts[0])
    mem = _meminfo(meminfo)
    total = mem.get("MemTotal")
    available = mem.get("MemAvailable", mem.get("MemFree"))
    if total:
        sample["mem_total_mib"] = round(total / 1024, 1)
        if available is not None:
            sample["mem_used_mib"] = round((total - available) / 1024, 1)
    disk = _df_percent(df_text)
    if disk is not None:
        sample["disk_used_pct"] = disk
    rx, tx = _proc_net(netdev)
    sample["net_rx_bytes"] = rx
    sample["net_tx_bytes"] = tx
    if all(sample[key] is None for key in FIELDS):
        sample["freshness"] = "unknown"
        sample["detail"] = "the command output did not contain the expected fields"
    return sample


def parse_darwin(sysctl_text: str, df_text: str, netstat_text: str) -> dict[str, object]:
    sample = empty_sample("measured", "fresh")
    numbers = re.findall(r"[-+]?\d+(?:\.\d+)?", sysctl_text)
    # hw.ncpu, then load average values inside braces, then hw.memsize
    if len(numbers) >= 2:
        sample["cpu_load_1m"] = _float(numbers[1])
    mem = re.search(r"(\d{6,})", sysctl_text)
    if mem:
        sample["mem_total_mib"] = round(int(mem.group(1)) / (1024 * 1024), 1)
    disk = _df_percent(df_text)
    if disk is not None:
        sample["disk_used_pct"] = disk
    rx, tx, saw = _netstat_bytes(netstat_text)
    if saw:
        sample["net_rx_bytes"] = rx
        sample["net_tx_bytes"] = tx
    if all(sample[key] is None for key in FIELDS):
        sample["freshness"] = "unknown"
    return sample


def assemble_local(kernel: str, load: str, mem: str, df_text: str, net: str, vm_stat: str = "") -> dict[str, object]:
    """Linux uses /proc text. Darwin uses sysctl, df, netstat, and vm_stat. Other kernels stay unknown."""
    name = kernel.strip().split()[0] if kernel.strip() else ""
    if name == "Linux":
        return parse_linux(load, mem, df_text, net)
    if name == "Darwin":
        sample = parse_darwin(load, df_text, net)
        used, total = parse_vm_stat(vm_stat)
        if used is not None:
            sample["mem_used_mib"] = used
        if total is not None and sample.get("mem_total_mib") is None:
            sample["mem_total_mib"] = total
        return sample
    return empty_sample("unknown", "unknown", f"no local adapter for {name or 'empty'}")


def illustrative(label: str) -> dict[str, object]:
    """Labeled demo numbers. Callers must keep source=illustrative."""
    sample = empty_sample("illustrative", "illustrative", "demo illustration, not a measurement")
    sample["cpu_load_1m"] = 0.2
    sample["mem_used_mib"] = 512.0
    sample["mem_total_mib"] = 1024.0
    sample["disk_used_pct"] = 10
    sample["net_rx_bytes"] = 0
    sample["net_tx_bytes"] = 0
    sample["detail"] = f"illustrative sample for {label}"
    return sample


def _float(token: str) -> float | None:
    try:
        return float(token)
    except ValueError:
        return None


def _meminfo(text: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        digits = rest.strip().split()
        if digits and digits[0].isdigit():
            found[key] = int(digits[0])
    return found


def _df_percent(text: str) -> int | None:
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    parts = lines[-1].split()
    for token in parts:
        if token.endswith("%") and token[:-1].isdigit():
            return int(token[:-1])
    return None


def _netstat_bytes(text: str) -> tuple[int, int, bool]:
    """Sum Ibytes and Obytes using the header, not fixed column numbers."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return 0, 0, False
    header = lines[0].split()
    try:
        ibytes = header.index("Ibytes")
        obytes = header.index("Obytes")
    except ValueError:
        return 0, 0, False
    rx = tx = 0
    saw = False
    for line in lines[1:]:
        parts = line.split()
        if len(parts) <= max(ibytes, obytes):
            continue
        if parts[0] in {"lo0", "lo"}:
            continue
        try:
            rx += int(parts[ibytes])
            tx += int(parts[obytes])
            saw = True
        except ValueError:
            continue
    return rx, tx, saw


def parse_vm_stat(text: str, page_size: int = 16384) -> tuple[float | None, float | None]:
    """Return used and total MiB from a vm_stat fixture. Missing fields stay unknown."""
    pages: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        digits = "".join(ch for ch in value if ch.isdigit())
        if digits:
            pages[key.strip()] = int(digits)
    needed = ("Pages free", "Pages active", "Pages inactive", "Pages wired down", "Pages speculative")
    if not any(name in pages for name in needed):
        return None, None
    total_pages = sum(pages.get(name, 0) for name in needed)
    used_pages = pages.get("Pages active", 0) + pages.get("Pages wired down", 0)
    if page_size <= 0:
        return None, None
    return round(used_pages * page_size / (1024 * 1024), 1), round(total_pages * page_size / (1024 * 1024), 1)


def _proc_net(text: str) -> tuple[int | None, int | None]:
    rx = tx = 0
    saw = False
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        if name.strip() == "lo":
            continue
        numbers = rest.split()
        if len(numbers) < 9:
            continue
        try:
            rx += int(numbers[0])
            tx += int(numbers[8])
            saw = True
        except ValueError:
            continue
    if not saw:
        return None, None
    return rx, tx
