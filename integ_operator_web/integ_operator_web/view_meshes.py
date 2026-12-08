"""Verified, optional display-only meshes. Never used by the control or collision model."""

import hashlib
import json
from pathlib import Path

from aiohttp import web


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class ViewMeshes:
    def __init__(self, directory, model, lookup):
        self.directory = Path(directory).resolve()
        manifest = self.directory / 'manifest.json'
        data = json.loads(manifest.read_text())
        if data['format'] != 1 or sha256(model) != data['model_sha256']:
            raise ValueError('display mesh cache does not match the selected Robot Model')
        self.version = sha256(manifest)[:24]
        self._files = {}
        self._lookup = lookup
        self._uris = {}
        for uri, asset in data['assets'].items():
            source = lookup(uri.removeprefix('package://'))
            if source is None or sha256(source) != asset['source_sha256']:
                raise ValueError(f'display mesh source changed: {uri}; regenerate the cache')
            prepared = (self.directory / asset['file']).resolve()
            if not prepared.is_relative_to(self.directory) or sha256(prepared) != asset['sha256']:
                raise ValueError(f'invalid display mesh cache: {uri}')
            if sha256(Path(str(prepared) + '.gz')) != asset['gzip_sha256']:
                raise ValueError(f'invalid compressed display mesh: {uri}')
            self._files[Path(source).resolve()] = prepared
            self._uris[uri.removeprefix('package://')] = prepared

    def resolve(self, source):
        # Non-STL resources remain unchanged; the generator lists all visual STL meshes.
        return self._files.get(Path(source).resolve(), source)

    @property
    def prefix(self):
        return f'/view-mesh/{self.version}/'

    def add_routes(self, app, sessions):
        # The same cache object is shared by status and arm during app assembly.
        if getattr(self, '_app', None) is app:
            return
        self._app = app

        async def mesh(request):
            if sessions.session_of(request) is None:
                raise web.HTTPUnauthorized()
            path = request.match_info['path']
            file = self._uris.get(path) or self._lookup(path)
            if file is None:
                raise web.HTTPNotFound()
            return web.FileResponse(file, headers={'Cache-Control': 'private, max-age=3600'})

        app.router.add_get(self.prefix + '{path:.+}', mesh)
