"""Same-process Cartesian routes, login, fencing and interruptible command startup."""
import asyncio
import json
from pathlib import Path

import pytest

from integ_operator_web.arm.jog import JogPage
from integ_operator_web.arm.model import load_arm_model
from integ_operator_web.cartesian.runtime import Runtime, identity, load_settings
from test_arm_console import setup as setup
from test_arm_page import build, run, login, connect, command, next_of
from test_cartesian_runtime import robot as robot, SETTINGS

WEB = Path(__file__).resolve().parents[1] / 'web'


def both(console, **kwargs):
    app, arm = build(console)
    jog = JogPage(arm, **kwargs)
    jog.add_routes(app)
    app.router.add_static('/static/', WEB)
    console.release('s1')
    return app, jog


async def end_connect(client):
    ws = await client.ws_connect('/ws/jog')
    await next_of(ws, 'auth_ok')
    return ws, (await next_of(ws, 'status'))['cartesian']


def test_same_port_serves_page_assets_and_one_login(setup):
    console, driver, _ = setup
    app, page = both(console)

    async def scenario(client):
        response = await client.get('/jog')
        assert response.status == 200
        html = await response.text()
        assert 'href="/arm"' in html and 'href="/jog" aria-current="page"' in html
        assert (await client.get('/static/jog/jog.mjs')).status == 200
        assert (await client.get('/static/jog/vendor/URDFLoader.js')).status == 200
        assert (await client.get('/api/jog/model')).status == 401
        assert (await client.get('/api/jog/exits')).status == 401
        config = await (await client.get('/api/jog/config')).json()
        assert config['integrated'] and config['primary_console'] == '/arm'
        assert await login(client) == 200
        arm, _ = await connect(client)
        ws, state = await end_connect(client)
        assert not state['can_arm'] and 'jog-config' in state['result']
        assert (await command(ws, 'acquire'))['ok']
        assert (await command(arm, 'acquire'))['error'] == 'lease_busy'
        assert (await command(ws, 'arm'))['error'] == 'jog_motion_disabled'
        await command(ws, 'release')
        assert (await command(arm, 'acquire'))['ok']
        assert not driver.sent

    run(app, scenario)


@pytest.mark.parametrize('sides', [('left',), ('right',), ('left', 'right')])
def test_runtime_reads_live_model_and_parameters_without_another_process(setup, robot, sides):
    console, driver, _ = setup
    xml, parameters, positions = robot
    names = [n for n in parameters['joints'] if n.split('_')[0] in sides]
    # Deliberately retain different visual-only selection: /jog must use live control geometry.
    console.model = load_arm_model(xml, names)
    console.update(positions=positions)
    app, page = both(console, settings=SETTINGS)

    async def scenario(client):
        await login(client)
        for _ in range(100):
            await page._refresh_runtime()
            if page._loading:
                await page._loading
            if page.runtime:
                break
            await asyncio.sleep(.01)
        assert page.runtime and page.runtime.keyboard is None
        ws, state = await end_connect(client)
        assert set(state['arms']) == set(sides)
        assert state['controlled_joint_names'] == names
        assert state['readonly'] and not state['can_arm']
        model = await (await client.get('/api/jog/model')).json()
        assert model['model_hash'] == console.model.source_sha256
        assert model['frame'] == SETTINGS['base_frame']
        assert '<collision>' not in model['urdf']
        assert not driver.sent
        await ws.close()

    run(app, scenario)


def test_heartbeat_and_halt_interrupt_pending_motion_start(setup, robot):
    console, _, _ = setup
    xml, parameters, positions = robot
    console.model = load_arm_model(xml, parameters['joints'])
    console.update(positions=positions)
    app, page = both(console)
    page.runtime = Runtime(xml, parameters['joints'], parameters, SETTINGS, lambda _: None)
    page._runtime_error = ''

    async def scenario(client):
        await login(client)
        ws, _ = await end_connect(client)
        await command(ws, 'acquire')
        await next_of(ws, 'status')
        keyboard = page.runtime.keyboard
        entry = next(iter(page._connections.values()))
        keyboard.entry, keyboard.epoch, keyboard.input_at = entry, 'press', __import__('time').monotonic()
        pending = asyncio.get_running_loop().create_future()
        called = []

        async def rpc(connection, kind, body):
            called.append(kind)
            return await pending if kind == 'begin_motion' else {}

        page._rpc = rpc
        await ws.send_json({'type': 'velocity', 'id': 'move', 'epoch': 'press', 'seq': 1,
                            'robot_direction': 'x+', 'speed_mm_s': .5})
        for _ in range(100):
            if keyboard.starting:
                break
            await asyncio.sleep(.001)
        assert keyboard.starting
        assert (await command(ws, 'heartbeat', epoch='press', seq=1))['ok']
        assert (await command(ws, 'halt', epoch='press', seq=2))['ok']
        pending.set_result({})
        reply = await next_of(ws, 'result')
        assert reply['id'] == 'move' and reply['error'] == 'input_cancelled'
        assert called == ['begin_motion', 'stop'] and keyboard.task is None
        await ws.close()

    run(app, scenario)


def test_configuration_change_fences_armed_input_and_waits_for_release(setup, robot):
    console, _, _ = setup
    xml, parameters, positions = robot
    console.model = load_arm_model(xml, parameters['joints'])
    console.update(positions=positions)
    app, page = both(console, settings=SETTINGS)
    page.runtime = Runtime(xml, parameters['joints'], parameters, SETTINGS, lambda _: None)
    page._runtime_key, page._runtime_error = identity(console), ''

    async def scenario(client):
        await login(client)
        ws, _ = await end_connect(client)
        await command(ws, 'acquire')
        await next_of(ws, 'status')
        keyboard = page.runtime.keyboard
        keyboard.entry = next(iter(page._connections.values()))
        keyboard.epoch = 'old-input'
        console.model = load_arm_model(xml.replace('name="analytic"', 'name="changed"'), parameters['joints'])
        await page._refresh_runtime()
        assert not keyboard.epoch and not page._loading
        assert console.authority.owner() is not None  # Never silently transfers a lease.
        assert (await command(ws, 'velocity', epoch='old-input', seq=1,
                              robot_direction='x+', speed_mm_s=.5))['error'] == 'jog_motion_disabled'
        await command(ws, 'release')

    run(app, scenario)


def test_configuration_requires_explicit_frames_and_valid_collision_policy(tmp_path):
    path = tmp_path / 'jog.yaml'
    path.write_text(json.dumps(SETTINGS))
    assert load_settings(path) == SETTINGS
    path.write_text(json.dumps(SETTINGS | {'base_frame': ''}))
    with pytest.raises(ValueError):
        load_settings(path)
    path.write_text(json.dumps(SETTINGS | {'collision': {'minimum_distance_m': 0}}))
    with pytest.raises((TypeError, ValueError)):
        load_settings(path)


def test_readonly_lift_and_arm_model_can_load_while_arm_page_owns_control(setup, robot, tmp_path):
    import xml.etree.ElementTree as ET
    console, driver, _ = setup
    xml, parameters, positions = robot
    root = ET.fromstring(xml)
    mount = root.find("joint[@name='mount']")
    mount.set('type', 'prismatic')
    ET.SubElement(mount, 'axis', xyz='0 0 1')
    ET.SubElement(mount, 'limit', lower='-1', upper='1', velocity='.1')
    xml = ET.tostring(root, encoding='unicode')
    names = [n for n in parameters['joints'] if n.startswith('left_')] + ['mount']
    settings = SETTINGS | {'arms': {'left': 'left_tcp'}, 'collision': None}
    path = tmp_path / 'observe.yaml'
    path.write_text(json.dumps(settings))
    assert load_settings(path) == settings
    console.model = load_arm_model(xml, names)
    console.update(positions=positions | {'mount': .2})
    app, page = build(console)
    jog = JogPage(page, settings=settings)
    jog.add_routes(app)
    owner = console.authority.owner()

    async def scenario(client):
        await login(client)
        await jog._refresh_runtime()
        await jog._loading
        assert jog.runtime and jog.runtime.keyboard is None
        ws, state = await end_connect(client)
        assert state['arms'] == ['left'] and state['controlled_joint_names'] == names
        assert state['feedback_fresh'] and state['readonly'] and not state['can_arm']
        assert state['lease'] == 'other' and 'Rolling' in state['motion_disabled_reason']
        assert (await client.get('/api/jog/model')).status == 200
        assert (await command(ws, 'arm'))['error'] == 'jog_motion_disabled'
        assert console.authority.owner() == owner and not driver.sent

    run(app, scenario)


def execution_setup(setup, robot, settings):
    from test_rolling_output import ready
    console, port, output, access, _ = ready(setup)
    access.release('jog')
    xml, parameters, positions = robot
    console.model = load_arm_model(xml, parameters['joints'])
    console.update(positions=positions)
    output.bridge.rolling_parameters = None
    app, page = both(console, settings=settings)
    return app, page, console, port, output, parameters


async def until_owned(ws):
    for _ in range(100):
        message = await next_of(ws, 'status')
        if message['lease'] == 'you':
            return message['cartesian']
    raise AssertionError('lease status did not update')


def test_executable_entry_without_rolling_reports_error_and_never_calls_motion(setup, robot):
    app, page, console, port, output, _ = execution_setup(setup, robot, SETTINGS | {'collision': None})
    def unexpected_begin(*_):
        raise AssertionError('Missing Rolling must not reach a mode switch or sender reset')
    output.begin = unexpected_begin

    async def scenario(client):
        await login(client)
        await page._refresh_runtime()
        await page._loading
        arm, _ = await connect(client)
        ws, state = await end_connect(client)
        assert not state['readonly'] and not state['can_arm']
        assert state['execution_error']['code'] == 'rolling_unavailable'
        assert 'motion_disabled_reason' not in state
        assert (await command(ws, 'arm'))['error'] == 'lease_required'
        assert (await command(ws, 'acquire'))['motion_enabled']
        state = await until_owned(ws)
        assert state['can_check_execution'] and not state['can_arm']
        assert (await command(arm, 'acquire'))['error'] == 'lease_busy'
        for kind in ('arm', 'velocity', 'move', 'move_rpy', 'move_pose', 'begin_motion'):
            reply = await command(ws, kind)
            assert reply['error'] == 'rolling_unavailable'
            assert '未发送' in reply['message']
        assert not port.sent and port.phase == 0
        assert (await client.get('/api/jog/model')).status == 200
        await command(ws, 'release')
        assert (await command(arm, 'acquire'))['ok']

    run(app, scenario)


def test_collision_config_error_keeps_model_and_reports_on_execution_request(setup, robot):
    app, page, console, port, output, parameters = execution_setup(setup, robot, SETTINGS | {'collision': None})
    output.bridge.rolling_parameters = parameters

    async def scenario(client):
        await login(client)
        await page._refresh_runtime()
        await page._loading
        assert page.runtime and page.runtime.keyboard is None
        ws, state = await end_connect(client)
        assert not state['readonly'] and state['execution_error']['code'] == 'collision_policy'
        assert (await client.get('/api/jog/model')).status == 200
        await command(ws, 'acquire')
        await until_owned(ws)
        assert (await command(ws, 'arm'))['error'] == 'collision_policy'
        assert not port.sent
        await command(ws, 'release')

    run(app, scenario)


def test_executable_entry_uses_keyboard_when_rolling_and_planner_are_ready(setup, robot):
    app, page, console, port, output, parameters = execution_setup(setup, robot, SETTINGS)
    output.bridge.rolling_parameters = parameters

    async def scenario(client):
        await login(client)
        await page._refresh_runtime()
        await page._loading
        assert page.runtime and page.runtime.keyboard is not None
        ws, state = await end_connect(client)
        assert not state['readonly']
        await command(ws, 'acquire')
        state = await until_owned(ws)
        assert state['can_arm'] and not state.get('execution_error')
        result = await command(ws, 'arm')
        assert result['ok'] and result['epoch']
        assert not port.sent  # Taking over does not move or enable hardware.
        await command(ws, 'release')

    run(app, scenario)


def test_jtc_auxiliary_axis_mismatch_reports_before_planner_import_and_keeps_feedback(setup, robot):
    import xml.etree.ElementTree as ET
    app, page, console, port, output, parameters = execution_setup(setup, robot, SETTINGS | {'collision': None})
    root = ET.fromstring(console.model.source_xml)
    ET.SubElement(root, 'link', name='auxiliary_link')
    mount = ET.SubElement(root, 'joint', name='auxiliary_joint', type='revolute')
    ET.SubElement(mount, 'parent', link='body_frame')
    ET.SubElement(mount, 'child', link='auxiliary_link')
    ET.SubElement(mount, 'axis', xyz='0 0 1')
    ET.SubElement(mount, 'limit', lower='-1', upper='1', velocity='.1')
    names = list(parameters['joints']) + ['auxiliary_joint']
    console.model = load_arm_model(ET.tostring(root, encoding='unicode'), names)
    console.update(positions={**console.robot.positions, 'auxiliary_joint': .2})
    output.bridge.rolling_parameters = parameters

    async def scenario(client):
        await login(client)
        await page._refresh_runtime()
        await page._loading
        ws, state = await end_connect(client)
        assert state['arms'] == ['left', 'right'] and not state['readonly']
        assert state['execution_error']['code'] == 'real_axes'
        assert state['feedback_fresh']
        await command(ws, 'acquire')
        state = await until_owned(ws)
        assert state['can_check_execution']
        result = await command(ws, 'arm')
        assert result['error'] == 'real_axes' and '辅助移动轴' in result['message']
        assert not port.sent
        await command(ws, 'release')

    run(app, scenario)
