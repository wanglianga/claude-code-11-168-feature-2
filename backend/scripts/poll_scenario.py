"""Run the anonymous-poll unified event sample + anonymity boundary checks.

Usage (from backend/):
    .venv/bin/python scripts/poll_scenario.py

Exit code 0 means every scenario check passed. This exercises the real state
machine and the real HTTP router via FastAPI TestClient; it does not need a
running server or a browser.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.poll_scenario import run  # noqa: E402

if __name__ == "__main__":
    sys.exit(run())
