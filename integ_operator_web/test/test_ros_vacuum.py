"""Exercise the supervisor without a ROS graph or real devices."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from integ_operator_web.arm.console import ConsoleError
from integ_operator_web.arm.ros_vacuum import RosVacuum


def sample(**changes):
    stamp = SimpleNamespace(sec=1, nanosec=0)
    values = dict(hardware_configured=True, connected=True, data_fresh=True,
                  pump_output_valid=True, left_valve_output_valid=True, right_valve_output_valid=True,
                  vacuum_pump_on=False, left_solenoid_on=False, right_solenoid_on=False,
                  left_pressure_stamp=stamp, right_pressure_stamp=stamp, left_pressure_sensor_id='L',
                  right_pressure_sensor_id='R', left_pressure_valid=True, right_pressure_valid=True,
                  error='')
    return SimpleNamespace(**{**values, **changes})


@pytest.fixture
def bridge(monkeypatch):
    ready = threading.Event()
    client = Mock()

    def listen(self):
        self.clients = {'pump': client}
        ready.set()
        self.stop.wait(10)

    monkeypatch.setattr(RosVacuum, '_listen', listen)
    clock = [0.0]
    monitor = RosVacuum(lambda: clock[0])
    try:
        assert ready.wait(2)
        yield monitor, client, clock
    finally:
        monitor.close()
        assert not monitor.worker.is_alive()


def test_stale_output_and_invalid_pressure_never_authorize_a_write(bridge):
    monitor, client, clock = bridge
    assert monitor.status()['diagnostics']['subscription'] == 'waiting'
    assert monitor.status()['last_valid_at'] is None
    monitor.observe(sample())
    good = monitor.status()
    assert good['valid'] and good['last_valid_at']
    clock[0] = 1.01
    stale = monitor.status()
    assert stale['diagnostics'] == {'subscription': 'stale'}
    assert not stale['valid'] and stale['outputs']['pump'] is None
    with pytest.raises(ConsoleError):
        monitor.set_output('pump', True, False)
    monitor.observe(sample(data_fresh=False, right_pressure_valid=False))
    invalid = monitor.status()
    assert invalid['diagnostics'] == dict(digital='ok', analog='ok', left='ok', right='invalid',
                                          subscription='ok')
    assert invalid['last_valid_at'] == good['last_valid_at']
    with pytest.raises(ConsoleError):
        monitor.set_output('pump', True, False)
    client.call_async.assert_not_called()


def test_independent_faults_and_pressure_disabled(bridge):
    monitor, _, _ = bridge
    error = 'DI/DO: Modbus exception code 3'
    monitor.observe(sample(error=error, connected=False, data_fresh=False, pump_output_valid=False))
    state = monitor.status()
    assert state['message'] == error and not state['valid']
    assert state['diagnostics']['digital'] == 'fault' and state['diagnostics']['analog'] == 'ok'
    monitor.observe(sample(error='AI/AO: timeout', connected=False, data_fresh=False,
                           right_pressure_stamp=SimpleNamespace(sec=0, nanosec=0),
                           right_pressure_valid=False))
    health = monitor.status()['diagnostics']
    assert health['digital'] == 'ok' and health['analog'] == 'fault'
    monitor.observe(sample(left_pressure_sensor_id='', right_pressure_sensor_id='',
                           left_pressure_valid=False, right_pressure_valid=False))
    assert monitor.status()['valid'] and monitor.status()['diagnostics']['analog'] == 'disabled'


def test_worker_restarts_without_replaying_a_command(monkeypatch):
    fail = threading.Event()
    running = threading.Event()
    restarted = threading.Event()
    attempts = []
    client = Mock()

    def listen(self):
        attempts.append(1)
        self.clients = {'pump': client}
        if len(attempts) == 1:
            self.observe(sample())
            running.set()
            fail.wait(4)
            raise RuntimeError('executor exception')
        restarted.set()
        self.stop.wait(10)

    monkeypatch.setattr(RosVacuum, '_listen', listen)
    monitor = RosVacuum()
    try:
        assert running.wait(2)
        last = monitor.status()['last_valid_at']
        fail.set()
        assert restarted.wait(4)
        assert monitor.status()['last_valid_at'] == last
        assert not monitor.status()['valid']
        assert monitor.status()['diagnostics']['subscription'] == 'restarting'
        monitor.observe(sample())
        assert monitor.status()['valid'] and len(attempts) == 2
        client.call_async.assert_not_called()
    finally:
        monitor.close()


def test_timeout_removes_pending_request_without_replay(bridge):
    monitor, client, _ = bridge
    monitor.observe(sample())
    with pytest.raises(ConsoleError) as failure:
        monitor.set_output('pump', True, False)
    assert failure.value.code == 'vacuum_timeout'
    client.remove_pending_request.assert_called_once_with(client.call_async.return_value)
    monitor.observe(sample())
    assert not monitor.status()['busy'] and client.call_async.call_count == 1


def test_expected_state_and_single_request(bridge):
    monitor, client, _ = bridge
    monitor.observe(sample())
    with pytest.raises(ConsoleError):
        monitor.set_output('pump', False, True)
    client.call_async.assert_not_called()
    future = client.call_async.return_value
    future.add_done_callback.side_effect = lambda callback: callback(future)
    future.result.return_value = SimpleNamespace(accepted=True, enabled=True)
    monitor.set_output('pump', True, False)
    assert client.call_async.call_count == 1
    assert client.call_async.call_args.args[0].reason == 'operator_web'


@pytest.mark.parametrize('side', ['left_pump', 'right_pump'])
def test_ros_pump_start_requires_consistent_fresh_individual_feedback(bridge, side):
    monitor, _, clock = bridge
    pumps = monitor._pumps = Mock()
    monitor.observe(sample())
    for bits in ({}, {'left_pump': True, 'right_pump': False}):
        pumps.outputs.return_value = bits
        assert side not in monitor.status()['outputs']
        with pytest.raises(ConsoleError):
            monitor.set_output(side, True, False)
    pumps.outputs.return_value = {'left_pump': False, 'right_pump': False}
    with pytest.raises(ValueError):
        monitor.set_output(side, False, True)
    clock[0] += 1.1
    with pytest.raises(ConsoleError):
        monitor.set_output(side, True, False)
    pumps.start.assert_not_called()
    monitor.observe(sample())
    monitor.set_output(side, True, False)
    pumps.start.assert_called_once_with(side)
    pumps.outputs.return_value[side] = True
    monitor.observe(sample(vacuum_pump_on=True))
    assert monitor.status()['outputs'][side] is True
    with pytest.raises(ConsoleError):
        monitor.set_output(side, True, False)
    pumps.start.assert_called_once_with(side)


def test_independent_register_readback_expires_and_recovers_without_write(bridge):
    monitor, client, clock = bridge
    monitor.observe(sample(left_pump_speed_valid=True, left_pump_speed_voltage=0.0,
                           left_pump_speed_raw=0, right_pump_speed_valid=False))
    values = monitor.status()['speeds']
    assert values['left'] == dict(valid=True, voltage=0.0, raw=0)
    assert values['right'] == dict(valid=False, voltage=None, raw=None)
    clock[0] += 1.1
    assert monitor.status()['speeds']['left'] == dict(valid=False, voltage=None, raw=None)
    monitor.observe(sample(left_pump_speed_valid=True, left_pump_speed_voltage=5.0,
                           left_pump_speed_raw=10000, right_pump_speed_valid=True,
                           right_pump_speed_voltage=1.25, right_pump_speed_raw=2500))
    values = monitor.status()['speeds']
    assert values['left'] == dict(valid=True, voltage=5.0, raw=10000)
    assert values['right'] == dict(valid=True, voltage=1.25, raw=2500)
    client.call_async.assert_not_called()


def test_speed_uses_supervised_client_and_never_replays_on_rejection(bridge, monkeypatch):
    import sys
    # The standalone web CI has no private driver messages installed.
    monkeypatch.setitem(sys.modules, 'rt_control_interfaces.srv',
                        SimpleNamespace(SetVacuumSpeed=SimpleNamespace(Request=SimpleNamespace)))
    monitor, client, clock = bridge
    monitor.clients['right_speed'] = client
    monitor.observe(sample(right_pump_speed_valid=True, right_pump_speed_voltage=1.5,
                           right_pump_speed_raw=3000))
    future = client.call_async.return_value
    future.add_done_callback.side_effect = lambda callback: callback(future)
    future.result.return_value = SimpleNamespace(accepted=False, error=SimpleNamespace(
        message='analog speed readback mismatch'))
    with pytest.raises(ConsoleError) as error:
        monitor.set_speed('right', 2.5)
    assert error.value.code == 'vacuum_speed_rejected'
    assert client.call_async.call_args.args[0].voltage == 2.5
    assert monitor.status()['speeds']['right']['voltage'] == 1.5
    clock[0] += 1.1
    with pytest.raises(ConsoleError):
        monitor.set_speed('right', 1.0)
    assert client.call_async.call_count == 1
