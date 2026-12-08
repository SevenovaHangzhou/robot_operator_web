from concurrent.futures import Future
import threading
from types import SimpleNamespace as NS

import pytest
from integ_operator_web.head.ros_bridge import HeadBridge


@pytest.mark.parametrize('status,code,state', [(4, 0, 'succeeded'), (4, 1, 'failed'), (5, 0, 'cancelled'), (6, 1, 'failed')])
def test_head_bridge_maps_actual_action_results_after_acceptance(status, code, state):
    terminal = Future()
    accepted = Future()
    accepted.set_result(NS(accepted=True, get_result_async=lambda: terminal))
    bridge = NS(_client=NS(send_goal_async=lambda goal: accepted), _goal=None,
                _lock=threading.Lock(), _wait=lambda future, message: future.result())
    result = HeadBridge.publish(bridge, [.1, .2])
    assert not result.done()
    terminal.set_result(NS(status=status, result=NS(error=NS(code=code, message=''))))
    assert result.result()['state'] == state
