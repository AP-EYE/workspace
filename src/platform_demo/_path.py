"""Put ``src/`` on the import path so the demo scripts can import the ``ap_eye`` platform package."""

import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parents[1])
if SRC not in sys.path:
    sys.path.insert(0, SRC)
