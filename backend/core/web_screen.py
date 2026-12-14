"""빌드된 콘솔 화면과 Vite 정적 자산을 같은 출처로 제공한다."""

from pathlib import Path

from fastapi import APIRouter
from starlette.responses import FileResponse, HTMLResponse, Response
from starlette.staticfiles import StaticFiles

from backend.common.errors import NO_STORE

_WEB_ROOT = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
WEB_PATHS = ('/', '/setup', '/login', '/tc', '/tools')
router = APIRouter(include_in_schema=False)


def web_screen(status_code: int = 200) -> Response:
    index = _WEB_ROOT / 'index.html'
    if index.is_file():
        return FileResponse(index, status_code=status_code, headers=NO_STORE)
    return HTMLResponse(
        '<!doctype html><html lang="ko"><meta charset="utf-8">'
        '<title>qarness</title><h1>불러오지 못했습니다.</h1>'
        '<form method="get"><button>다시 시도</button></form></html>',
        status_code=503,
        headers=NO_STORE,
    )


def _show_web_screen() -> Response:
    return web_screen()


for path in WEB_PATHS:
    router.add_api_route(path, _show_web_screen, methods=['GET', 'HEAD'])


def web_assets() -> StaticFiles | None:
    assets = _WEB_ROOT / 'assets'
    return StaticFiles(directory=assets) if assets.is_dir() else None
