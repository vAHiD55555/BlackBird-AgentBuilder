#!/usr/bin/env python3
"""Run Guardian's passive monitoring probes from an external host or cron job.

Targets come only from GUARDIAN_MONITOR_TARGETS (environment or a local .env
file). They cannot be supplied by chat/model output. The script prints one
JSON report and exits 0 only when at least one target is configured and every
target is healthy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from guardian.monitor import run_probes  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BlackBird Guardian passive monitoring probes")
    parser.add_argument("--env-file", default=".env", help="optional env file (default: .env if present)")
    parser.add_argument("--timeout", type=float, default=None, help="per-target timeout in seconds")
    args = parser.parse_args(argv)

    env_path = Path(args.env_file)
    if not env_path.is_absolute():
        env_path = ROOT / env_path
    _load_env_file(env_path)

    targets = os.environ.get("GUARDIAN_MONITOR_TARGETS", "")
    timeout = args.timeout
    if timeout is None:
        try:
            timeout = float(os.environ.get("GUARDIAN_MONITOR_TIMEOUT_S") or 5.0)
        except ValueError:
            timeout = 5.0

    report = run_probes(targets, timeout_s=timeout)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
