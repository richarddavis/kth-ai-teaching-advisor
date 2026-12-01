"""Entry point used by the plugin's .mcp.json: python3 server/run.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("KTHAI_DB", os.path.join(os.path.dirname(HERE), "data", "corpus.sqlite"))

from kthai.mcp_server import main  # noqa: E402

main()
