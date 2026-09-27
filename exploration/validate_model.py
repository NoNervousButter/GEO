"""Historical compatibility entry point.

Runtime rules live in app.model; test fixtures live in app.testing; this
file contains no validation implementation.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import SCHEMA_PATH as SCHEMA  # noqa: E402
from app.legacy_validation import run_validation  # noqa: E402
from app.model import *  # noqa: E402,F401,F403
from app.testing import seed_configuration, snapshots, uid  # noqa: E402


if __name__ == "__main__":
    run_validation()
