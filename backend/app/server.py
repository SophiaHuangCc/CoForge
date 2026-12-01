"""One process serving the website and the API, for hosting CoForge for a team.

    uvicorn app.server:site --host 0.0.0.0 --port 8010

/api/*  -> the FastAPI app (the same paths the dev proxy uses)
/*      -> the built React site (frontend/dist), with index.html for client routes
"""
import os
from pathlib import Path
from starlette.responses import FileResponse, PlainTextResponse
from starlette.staticfiles import StaticFiles
from .main import app

DIST = Path(os.getenv('COFORGE_STATIC_DIR') or Path(__file__).resolve().parents[2] / 'frontend' / 'dist')


class Site:
    def __init__(self, api, dist):
        self.api = api
        self.dist = Path(dist)
        self.static = StaticFiles(directory=str(self.dist), check_dir=False)

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            return await self.api(scope, receive, send)
        path = scope.get('path', '')
        if path == '/api' or path.startswith('/api/'):
            inner = dict(scope)
            inner['root_path'] = scope.get('root_path', '') + '/api'
            return await self.api(inner, receive, send)
        if scope['type'] != 'http':
            return
        index = self.dist / 'index.html'
        if not index.is_file():
            response = PlainTextResponse('The website is not built. Run: npm --prefix frontend run build', status_code=503)
            return await response(scope, receive, send)
        candidate = (self.dist / path.lstrip('/')).resolve()
        if path not in ('', '/') and candidate.is_file() and self.dist.resolve() in candidate.parents:
            return await self.static(scope, receive, send)
        # Client-side routes such as /?join=... fall back to the app shell.
        response = FileResponse(index, headers={'Cache-Control': 'no-cache'})
        return await response(scope, receive, send)


site = Site(app, DIST)
