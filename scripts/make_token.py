#!/usr/bin/env python3
"""Create a password entry for GUARDIAN_USERS. No secrets on the command line.

Usage:
    python3 scripts/make_token.py --user admin@example.com --role ADMIN

Then paste the printed line into GUARDIAN_USERS (comma-separated for more users).
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guardian.auth import hash_password  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Guardian password entry generator")
    parser.add_argument("--user", required=True, help="username or email")
    parser.add_argument("--role", default="USER",
                    choices=("USER", "ADMIN", "ADMIN_AI", "MANAGER_AI"))
    args = parser.parse_args()

    password = getpass.getpass("password: ")
    if len(password) < 10:
        print("password must be at least 10 characters", file=sys.stderr)
        return 2
    if password != getpass.getpass("repeat: "):
        print("passwords do not match", file=sys.stderr)
        return 2
    print(f"{args.user.strip().lower()}:{hash_password(password)}:{args.role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
