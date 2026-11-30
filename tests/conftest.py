"""Make `python3 -m pytest` work from a fresh checkout.

The package lives in src/ and does not have to be installed. This runs before
the test modules are imported.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
