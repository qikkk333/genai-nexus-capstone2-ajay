"""Veldra MCP server. Start it with: python -m server"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

# backend.py lives in data/, which is not a package, so we add that folder to the import path.
sys.path.insert(0, str(DATA))
