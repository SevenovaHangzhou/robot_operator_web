"""Admission and stop semantics for the fixed-15, unbounded M-09 contract."""
from copy import deepcopy

import numpy as np
import pytest

from integ_operator_web.cartesian.current_stream import CurrentStream
from integ_operator_web.cartesian.errors import JogError
from integ_operator_web.cartesian.rolling_capacity import point_capacity
from integ_operator_web.cartesian.rolling_stream import Knot, validate_window
from test_rolling_output import ready, window
from test_arm_console import setup as setup  # noqa: F401


@pytest.mark.parametrize('buffer,queued,budget,expected', [
    (64, False, 0, 64), (0, False, 0, None), (0, True, 65536, 65536),
    (512, True, 65536, 512), (65536, True, 512, 512)])
def test_capacity_is_the_configured_admission_not_a_wire_constant(buffer, queued, budget, expected):
    assert point_capacity(dict(buffer_capacity=buffer, queued_source_enabled=queued,
                               queued_source_input_point_capacity=budget)) == expected


@pytest.mark.parametrize('change', [dict(buffer_capacity=-1), dict(buffer_capacity=1),
    dict(buffer_capacity=True), dict(queued_source_enabled=1),
    dict(queued_source_input_point_capacity=0), dict(queued_source_input_point_capacity=1)])
def test_invalid_admission_is_not_treated_as_unlimited(change):
    with pytest.raises((ValueError, KeyError)):
        point_capacity(dict(buffer_capacity=0, queued_source_enabled=True,
                            queued_source_input_point_capacity=65536) | change)


def test_output_admits_4097_points_and_rejects_budget_overrun_before_publish(setup):
    console, port, output, _, identity = ready(setup)
    output.bridge.rolling_parameters.update(buffer_capacity=0, queued_source_enabled=True,
                                            queued_source_input_point_capacity=4097)
    output.begin('jog', identity)
    target = window(len(console.joint_names))
    target['points'] = [dict(deepcopy(target['points'][0]),
        time_from_start={'sec':0, 'nanosec': i*100000}) for i in range(4097)]
    output.publish('jog', {'window': target})
    assert len(port.sent[0]['points']) == 4097
    target['points'].append(dict(deepcopy(target['points'][-1]),
                                time_from_start={'sec':0, 'nanosec':409700000}))
    with pytest.raises(ValueError):
        output.publish('jog', {'window':target})
    assert len(port.sent) == 1


def test_stop_position_guard_is_reported_as_an_abnormal_stop():
    stream = CurrentStream(None, dict(replace_lead_ms=4, max_horizon_ms=600, buffer_capacity=0), 0)
    with pytest.raises(JogError) as caught:
        stream.acknowledge(dict(phase=4, state_age_s=.01, controller=dict(
            epoch=1, last_sequence=1, last_result=0, state=2, stop_reason=7)))
    assert caught.value.code == 'rolling_stopped'
    assert '位置保护' in str(caught.value)
    assert caught.value.details['stop_reason'] == 7
    assert not stream.finished


def test_client_cubic_check_does_not_claim_the_old_constant_acceleration_stop_proof():
    # q=3t²-2t³ is inside limits; the removed velocity-envelope estimate crossed 1.05.
    q0, q1 = np.zeros(15), np.zeros(15)
    a0, a1 = np.zeros(15), np.zeros(15)
    q1[5], a0[5], a1[5] = 1., 6., -6.
    validate_window([Knot(0,q0,np.zeros(15),a0), Knot(1000000000,q1,np.zeros(15),a1)],
                    -100.,1.05,100.,10.,100.)


@pytest.mark.parametrize('bounded', [None, True])
def test_old_sequence_binding_rejected_before_mode_or_hold_query(setup, bounded):
    from integ_operator_web.arm.console_types import ConsoleError
    console, port, output, _, identity = ready(setup)
    port.POINTS_BOUNDED = bounded
    calls = []
    console._select_mode = lambda *args: calls.append('mode')
    output.bridge.rolling_hold.query = lambda *args: calls.append('query')
    with pytest.raises(ConsoleError) as caught:
        output.begin('jog', identity)
    assert caught.value.code == 'jog_wire_mismatch'
    assert not calls and not port.sent and not console._jog_busy
