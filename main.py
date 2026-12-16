"""Entry file for hosts that start `python3 -u main.py` (Bot-Hosting.net).

Same as `python3 -m guardian`; the host's port variable is read by
guardian.config.Settings.from_env().
"""

from guardian.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
