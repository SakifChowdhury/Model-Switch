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


class VercelPathFixMiddleware:
    """
    Normalizes Vercel serverless request paths.

    When Vercel proxies or rewrites requests to api/index.py, the ASGI scope['path']
    can include prefixes like '/api/index.py' or '/api/index'. This middleware
    strips those artifacts so FastAPI routes match cleanly.
    """

    def __init__(self, inner_app):
        self.inner_app = inner_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path: str = scope.get("path", "")
            if path in ("/api/index.py", "/api/index"):
                scope["path"] = "/"
            elif path.startswith("/api/index.py/"):
                scope["path"] = path[len("/api/index.py") :]
            elif path.startswith("/api/index/"):
                scope["path"] = path[len("/api/index") :]
        await self.inner_app(scope, receive, send)


# Wrap app with the Vercel path normalization middleware
app = VercelPathFixMiddleware(app)

__all__ = ["app"]
