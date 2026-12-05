"""Directed topology. Unmeasured pairs are not drawn as connected."""

from __future__ import annotations

from typing import Any


def render_topology(devices: list[dict[str, Any]], links: list[dict[str, Any]], *, ascii_mode: bool) -> str:
    arrow = "->" if ascii_mode else "→"
    lines = [
        "Directed links",
        "Measured links are listed with their result. Candidates are not connections.",
        "A full mesh is not implied by the number of devices.",
    ]
    if not devices:
        lines.append("No devices in this state.")
        return "\n".join(lines)
    lines.append("")
    lines.append("Devices")
    for device in devices:
        origin = "this machine" if device["origin"] == "local" else "remote"
        lines.append(
            f"  {device['display_name']}  {origin}  user={device['ssh_username']}  id={device['id']}"
        )
        for endpoint in device["endpoints"]:
            lines.append(
                f"    {endpoint['host']}:{endpoint['port']}  address={endpoint['address_status']}  hostkey={endpoint['hostkey_status']}"
            )
    by_pair = {(item["src_device_id"], item["dst_device_id"]): item for item in links}
    names = {device["id"]: device["display_name"] for device in devices}
    verified = [item for item in links if item["status"] == "verified"]
    lines.append("")
    lines.append(f"Verified directed links: {len(verified)}")
    if not links:
        lines.append("No directed checks have been recorded. Nothing is shown as connected.")
    else:
        lines.append("Recorded directed checks:")
        for (src, dst), item in sorted(by_pair.items()):
            left = names.get(src, src)
            right = names.get(dst, dst)
            lines.append(f"  {left} {arrow} {right}  {item['status'].upper()}  {item.get('detail') or ''}")
    lines.append("Checks are directed and only count completed measurements.")
    return "\n".join(lines)
