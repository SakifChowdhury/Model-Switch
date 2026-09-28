"""
api/index.py
------------
Vercel Serverless Function entrypoint for the AI Model Router backend.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure the backend directory is in sys.path so 'app' module can be imported
root_dir = Path(__file__).resolve().parent.parent
backend_dir = root_dir / "backend"

if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Import the FastAPI app instance from backend/app/main.py
from app.main import app

# Export app as required by Vercel Python serverless builder
__all__ = ["app"]
