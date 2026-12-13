"""Test settings, applied before any crawlr module reads its config."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["CRAWLR_DATA_DIR"] = tempfile.mkdtemp(prefix="crawlr-test-")
os.environ["CRAWLR_WALK_ROUTER"] = "estimate"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
