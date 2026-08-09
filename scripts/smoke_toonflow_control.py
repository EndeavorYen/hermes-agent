"""Offline-only ToonFlow extension smoke; never contacts a provider."""

from __future__ import annotations

import argparse


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fake-server", action="store_true")
    parser.add_argument("--no-spend", action="store_true")
    args = parser.parse_args()
    if not (args.fake_server and args.no_spend):
        parser.error("this smoke requires --fake-server --no-spend")
    from plugins.toonflow_control import _run_status
    print(_run_status({}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
