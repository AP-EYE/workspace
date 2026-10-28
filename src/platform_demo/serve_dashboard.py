"""Start the platform dashboard (``ap_eye.dashboard``) on the local demo run."""

from __future__ import annotations

import os

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.dashboard import serve
from run_demo import main


if __name__ == "__main__":
    serve(main, int(os.environ.get("AP_EYE_PORT", "52173")))
