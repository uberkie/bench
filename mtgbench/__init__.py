"""Root shim so `python3 -m mtgbench` works from the repository root.

The real package lives in src/mtgbench. This directory is what Python finds
first when the current directory is the checkout, and it forwards every
submodule import there.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

__path__ = [str(_SRC / "mtgbench")]
__version__ = "0.1.0"
