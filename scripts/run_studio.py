"""Launch PM-DOS Studio V1 local web application.

Usage:
    python scripts/run_studio.py
    python scripts/run_studio.py --port 8765 --no-browser
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from planarmag.studio.server import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
