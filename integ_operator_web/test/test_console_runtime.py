"""Exercise the real Yomk registry, lifecycle and transport without a ROS node."""

import asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest
from yomk.msgs.server import ResStatus

from integ_operator_web.runtime.services import Command, RUNTIME, bind


def test_apps_are_isolated_and_closed_endpoints_cannot_command():
    async def scenario():
        apps = [web.Application(), web.Application()]
        calls = [[], []]
        endpoints = [bind(app, '/Arm', command=lambda kind, connection, body, i=i:
                          calls[i].append((kind, connection, body)))
                     for i, app in enumerate(apps)]
        clients = [TestClient(TestServer(app)) for app in apps]
        try:
            for client in clients:
                await client.start_server()
            endpoints[0].command('stop', 'owner', {})
            assert calls == [[('stop', 'owner', {})], []]
            await clients[0].close()
            with pytest.raises(RuntimeError, match='not running'):
                endpoints[0].command('stop', 'owner', {})
            endpoints[1].command('release', 'other', {})
            assert calls[1] == [('release', 'other', {})]
        finally:
            for client in clients:
                await client.close()
    asyncio.run(scenario())


def test_typed_endpoint_rejects_bad_payload_and_readonly_has_no_command():
    async def scenario():
        app, calls = web.Application(), []
        endpoint = bind(app, '/Arm', command=lambda *args: calls.append(args))
        bind(app, '/Status', snapshot=lambda _: {'connected': False})
        with pytest.raises(RuntimeError, match='not running'):
            endpoint.command('enable', 'owner', {})
        async with TestClient(TestServer(app)):
            owner = app[RUNTIME].owner
            response = owner.request('/Arm/command', {'kind': 'enable'})
            assert response.status == ResStatus.Invalid
            assert not calls
            response = owner.request('/Status/command', Command('enable', 'owner', {}))
            assert response.status != ResStatus.Succeeded
            assert not calls
            infos = owner.service_func_infos('/Arm')
            assert '/command' in infos
    asyncio.run(scenario())


def test_startup_failure_closes_already_registered_services(monkeypatch):
    from integ_operator_web.runtime.services import ConsoleService

    original = ConsoleService.init
    def initialize(self):
        return -1 if self.get_name() == '/Fail' else original(self)
    monkeypatch.setattr(ConsoleService, 'init', initialize)

    async def scenario():
        app = web.Application()
        endpoint = bind(app, '/Good', snapshot=lambda _: {})
        bind(app, '/Fail', snapshot=lambda _: {})
        client = TestClient(TestServer(app))
        try:
            with pytest.raises(RuntimeError, match='cannot initialize'):
                await client.start_server()
            assert app[RUNTIME].owner is None
            with pytest.raises(RuntimeError, match='not running'):
                endpoint.snapshot()
        finally:
            await client.close()
    asyncio.run(scenario())
