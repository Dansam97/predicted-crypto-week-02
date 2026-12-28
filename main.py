"""Sandbox entrypoint for predicted-crypto-week-02.

The grader runs this offline and scores exactly one thing: the
PREDICTED.json bind receipt copied into the output directory. The
live trading itself happens outside the sandbox, in python/bot.py.
"""

import os
import shutil
from pathlib import Path


def locate_receipt() -> Path:
    beside_me = Path(__file__).resolve().parent / "PREDICTED.json"
    if beside_me.exists():
        return beside_me
    return Path("/bot/PREDICTED.json")


def main() -> int:
    destination_dir = Path(os.environ.get("OUTPUT_DIR", "/output"))
    destination_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(locate_receipt(), destination_dir / "PREDICTED.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
