"""Read-only OpenClaw MCP Apps adapter. No browser mutation routes."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chart_app.server import create_app

if __name__ == "__main__":
    create_app(stdio=True).run(transport="stdio")
