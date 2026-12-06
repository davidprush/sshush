"""Job summaries that do not call a partial run complete."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sshush.jobs import is_success


def summarize_jobs(jobs: list[dict[str, Any]]) -> str:
    if not jobs:
        return "No jobs have been recorded."
    counts = Counter(str(job["status"]) for job in jobs)
    if all(is_success(str(job["status"])) for job in jobs):
        return f"All {len(jobs)} jobs succeeded."
    parts = [f"{name}={counts[name]}" for name in sorted(counts)]
    return "Not complete: " + ", ".join(parts)
