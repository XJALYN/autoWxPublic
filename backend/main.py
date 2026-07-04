"""AutoWeChat Python backend entry point."""

import os
import sys

# Ensure project root is on path
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import uvicorn

from backend.config import API_HOST, API_PORT, get_data_dir
from backend.database import init_db


def main() -> None:
    get_data_dir().mkdir(parents=True, exist_ok=True)
    init_db()
    uvicorn.run(
        "backend.api.routes:app",
        host=API_HOST,
        port=API_PORT,
        log_level="info",
        reload=False,
    )


if __name__ == "__main__":
    main()
