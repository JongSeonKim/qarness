"""API 프로세스 진입점: `uvicorn backend.main:app`."""

from backend.core.registrar import create_app

app = create_app()
