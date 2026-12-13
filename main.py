"""Entry point for hosts that start `gunicorn main:app` (Render's default for this service)."""
from app import app  # noqa: F401
