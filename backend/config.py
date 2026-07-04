import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    return Path(os.environ.get("AUTOWECHAT_DATA_DIR", ROOT_DIR / "data"))


def get_db_path() -> Path:
    return get_data_dir() / "autowechat.db"


def get_log_dir() -> Path:
    return get_data_dir() / "logs"


def get_images_dir() -> Path:
    return get_data_dir() / "images"


DATA_DIR = get_data_dir()
DB_PATH = get_db_path()
LOG_DIR = get_log_dir()
IMAGES_DIR = get_images_dir()

API_HOST = os.environ.get("AUTOWECHAT_API_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("AUTOWECHAT_API_PORT", "17890"))

MAX_CONCURRENCY = int(os.environ.get("AUTOWECHAT_MAX_CONCURRENCY", "2"))
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
WECHAT_APP_ID = os.environ.get("WECHAT_APP_ID", "")
WECHAT_APP_SECRET = os.environ.get("WECHAT_APP_SECRET", "")
WECHAT_API_BASE = os.environ.get("WECHAT_API_BASE", "")

DEFAULT_RSS_FEEDS = [
    "https://hnrss.org/frontpage",
    "https://feeds.feedburner.com/TechCrunch",
]

SENSITIVE_WORDS = ["违禁", "赌博", "色情", "暴力"]
