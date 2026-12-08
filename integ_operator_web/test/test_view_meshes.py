"""A display cache is accepted only when both source and generated assets match."""
import gzip
import json
from pathlib import Path

import pytest

from integ_operator_web.view_meshes import ViewMeshes, sha256


def fixture(tmp_path):
    model, source = tmp_path / 'robot.urdf', tmp_path / 'source.stl'
    model.write_text('<robot name="test"/>')
    source.write_bytes(b'original source')
    output = tmp_path / 'cache'
    output.mkdir()
    asset = output / 'small.stl'
    asset.write_bytes(b'small display')
    compressed = Path(str(asset) + '.gz')
    compressed.write_bytes(gzip.compress(asset.read_bytes(), mtime=0))
    manifest = {'format': 1, 'model_sha256': sha256(model), 'assets': {
        'package://robot_description/source.stl': {
            'file': asset.name, 'sha256': sha256(asset),
            'source_sha256': sha256(source), 'gzip_sha256': sha256(compressed)}}}
    (output / 'manifest.json').write_text(json.dumps(manifest))
    return output, model, source, asset


def test_cache_preserves_source_and_resolves_display_only(tmp_path):
    output, model, source, asset = fixture(tmp_path)
    cache = ViewMeshes(output, model, lambda _: source)
    assert cache.resolve(source) == asset
    assert source.read_bytes() == b'original source'
    assert cache.resolve(tmp_path / 'unlisted.dae') == tmp_path / 'unlisted.dae'


@pytest.mark.parametrize('changed', ['model', 'source', 'asset', 'compressed'])
def test_stale_or_tampered_cache_fails_closed(tmp_path, changed):
    output, model, source, asset = fixture(tmp_path)
    {'model': model, 'source': source, 'asset': asset,
     'compressed': Path(str(asset) + '.gz')}[changed].write_bytes(b'changed')
    with pytest.raises(ValueError):
        ViewMeshes(output, model, lambda _: source)


def test_shared_mesh_route_requires_login_and_serves_gzip(tmp_path):
    import asyncio
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from integ_operator_web.session import Sessions

    output, model, source, asset = fixture(tmp_path)
    cache = ViewMeshes(output, model, lambda _: source)
    async def scenario():
        app, sessions = web.Application(), Sessions('test', failure_delay=0)
        app.router.add_post('/api/login', sessions.login)
        cache.add_routes(app, sessions)
        cache.add_routes(app, sessions)
        async with TestClient(TestServer(app)) as client:
            url = cache.prefix + 'robot_description/source.stl'
            assert (await client.get(url)).status == 401
            assert (await client.post('/api/login', json={'token': 'test'})).status == 200
            response = await client.get(url, headers={'Accept-Encoding': 'gzip'})
            assert response.status == 200
            assert response.headers['Content-Encoding'] == 'gzip'
            assert response.headers['Cache-Control'].startswith('private')
            assert await response.read() == asset.read_bytes()
    asyncio.run(scenario())
