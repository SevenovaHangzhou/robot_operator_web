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
