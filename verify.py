"""Read-only live source check. It never touches AWS or Discord."""
from __future__ import annotations

import argparse
import json
import tomllib
from pathlib import Path

from jobfinder.match import is_target_job
from jobfinder.sources import (
    fetch_all,
    required_company_source_names,
    untracked_required_companies,
)


ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate configured ATS endpoints without sending messages.")
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="SOURCE_NAME",
        help="check one exact source name; repeat for multiple sources",
    )
    parser.add_argument(
        "--tier",
        action="append",
        type=int,
        choices=(1, 2, 3),
        help="check only this tier; repeat for multiple tiers (default: all)",
    )
    parser.add_argument(
        "--strict-zero",
        action="store_true",
        help="return a failure code when a reachable source currently has zero jobs",
    )
    parser.add_argument(
        "--required",
        action="store_true",
        help="check every source that covers a company in required_companies",
    )
    args = parser.parse_args()

    config = tomllib.loads((ROOT / "sources.toml").read_text(encoding="utf-8"))
    untracked_companies = untracked_required_companies(config)
    requested_names = set(args.only)
    if args.required:
        requested_names.update(required_company_source_names(config))
    jobs, statuses = fetch_all(
        config,
        tiers=set(args.tier or (1, 2, 3)),
        only=requested_names or None,
    )
    selected = {name.casefold() for name in requested_names}
    found_names = {str(status["name"]).casefold() for status in statuses}
    missing_names = sorted(name for name in selected if name not in found_names)
    eligible = sum(
        is_target_job(
            str(job.get("title") or ""),
            employment_type=str(job.get("employment_type") or ""),
        )
        for job in jobs
    )
    failures = [status for status in statuses if not status["ok"]]
    zero_sources = [status["name"] for status in statuses if status["ok"] and status["count"] == 0]
    summary = {
        "sources_checked": len(statuses),
        "sources_failed": len(failures),
        "sources_with_zero_jobs": zero_sources,
        "total_jobs": len(jobs),
        "internship_style_jobs": eligible,
        "unknown_requested_names": missing_names,
        "untracked_required_companies": untracked_companies,
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 1 if (
        failures or missing_names or untracked_companies
        or (args.strict_zero and zero_sources)
    ) else 0


if __name__ == "__main__":
    raise SystemExit(main())
