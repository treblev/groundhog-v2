from pathlib import Path
import os

import anthropic
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = Path(os.environ["GROUNDHOG_DB_PATH"])
DB_LOCK_TIMEOUT_SECONDS = float(os.environ.get("GROUNDHOG_DB_LOCK_TIMEOUT_SECONDS", "120"))
DB_BACKEND = os.environ.get("GROUNDHOG_DB_BACKEND", "local").strip().lower()
DB_QUACK_URI = os.environ.get("GROUNDHOG_DB_QUACK_URI", "").strip()
DB_QUACK_TOKEN = os.environ.get("GROUNDHOG_DB_QUACK_TOKEN", "")
DB_QUACK_CA_FILE = Path(os.environ["GROUNDHOG_DB_QUACK_CA_FILE"]) if os.environ.get("GROUNDHOG_DB_QUACK_CA_FILE") else None
DB_QUACK_DISABLE_SSL = os.environ.get("GROUNDHOG_DB_QUACK_DISABLE_SSL", "false").strip().lower() in {
    "1", "true", "yes", "on"
}


def database_lock_path(db_path: Path | str) -> Path:
    """Use the same advisory lock for relative paths and symlink aliases."""
    return Path(str(Path(db_path).resolve()) + ".lock")


DROP_FOLDER = BASE_DIR / "data" / "drop"
TRAINING_PRINCIPLES_FOLDER = Path(
    os.environ.get("GROUNDHOG_TRAINING_PRINCIPLES_FOLDER", BASE_DIR / "data" / "training")
)
SLEEP_DROP_FOLDER = BASE_DIR / "data" / "drop" / "sleep8"
WORKOUTS_DROP_FOLDER = BASE_DIR / "data" / "drop" / "workouts"
OPENCLAW_MEDIA_INBOUND_DIR = (
    Path(os.environ["GROUNDHOG_OPENCLAW_MEDIA_INBOUND_DIR"])
    if os.environ.get("GROUNDHOG_OPENCLAW_MEDIA_INBOUND_DIR")
    else None
)
OPENCLAW_MEDIA_STATE_PATH = Path(
    os.environ.get(
        "GROUNDHOG_OPENCLAW_MEDIA_STATE_PATH",
        BASE_DIR / "data" / "openclaw_activity_media_state.json",
    )
)
OLLAMA_VISION_MODEL = "qwen3-vl:latest"
OLLAMA_SQL_MODEL = "qwen3.6:latest"
OLLAMA_EMBEDDING_MODEL = "qwen3-embedding:0.6b"
OLLAMA_BASE_URL = os.environ.get("GROUNDHOG_OLLAMA_BASE_URL", "http://Vijays-MacBook-Pro.local:11434")
OLLAMA_CHAT_URL = f"{OLLAMA_BASE_URL}/api/chat"
OLLAMA_EMBED_URL = f"{OLLAMA_BASE_URL}/api/embed"
OLLAMA_EMBEDDINGS_URL = f"{OLLAMA_BASE_URL}/api/embeddings"

ASK_BUSINESS_TIMEZONE = os.environ.get("GROUNDHOG_ASK_TIMEZONE", "America/Phoenix")
ASK_ROUTING_ENABLED = os.environ.get("GROUNDHOG_ASK_ROUTING_ENABLED", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

WATCHLIST_FILE = BASE_DIR / "config" / "watchlist.txt"

def load_watchlist() -> list[tuple[str, str]]:
    result = []
    for line in WATCHLIST_FILE.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        ticker = parts[0]
        period = parts[1] if len(parts) > 1 else "2y"
        result.append((ticker, period))
    return result
