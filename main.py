"""Root re-export so `uvicorn main:app` works alongside `uvicorn app.main:app`."""

from app.main import app

__all__ = ["app"]
