import concurrent.futures
import threading

import pytest

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integ_operator_web.arm.authority import ArmAuthority
from integ_operator_web.arm.console_types import ConsoleError


def ready_authority(*args, **kwargs):
    authority = ArmAuthority(*args, **kwargs)
    authority.confirm_runtime_idle()
    return authority


def test_gateway_restart_cannot_grant_before_controller_reconciliation():
    authority = ArmAuthority(3.0)
    with pytest.raises(ConsoleError, match="启动对账"):
        authority.acquire("head", "page")
    authority.confirm_runtime_idle()
    permit = authority.acquire("head", "page")
    authority.begin_motion(permit)
    with pytest.raises(ConsoleError):
        authority.confirm_runtime_idle()


def test_joint_and_head_console_share_one_resource_even_for_same_login():
    authority = ready_authority(3.0)
    joint = authority.acquire("arm", "joint-page")
    with pytest.raises(ConsoleError, match="已持有"):
        authority.acquire("head", "head-page")
    authority.release(joint)
    head = authority.acquire("head", "head-page")
    with pytest.raises(ConsoleError):
        authority.acquire("arm", "joint-page")
    authority.require(head)


def test_simultaneous_acquisition_has_exactly_one_winner():
    authority, barrier = ready_authority(3.0), threading.Barrier(2)

    def acquire(entry):
        barrier.wait()
        try:
            return authority.acquire(entry, entry)
        except ConsoleError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(pool.map(acquire, ("arm", "head")))
    assert sum(p is not None for p in winners) == 1


def test_motion_reservation_blocks_other_entry_until_confirmed_stopped():
    authority = ready_authority(3.0)
    joint = authority.acquire("arm", "joint-page")
    authority.begin_motion(joint)
    with pytest.raises(ConsoleError):
        authority.release(joint)
    assert authority.poll(joint)["stop_required"]
    with pytest.raises(ConsoleError):
        authority.acquire("head", "head-page")
    authority.finish_motion(joint)
    head = authority.acquire("head", "head-page")
    with pytest.raises(ConsoleError):
        authority.require(joint)
    authority.require(head)


def test_lost_heartbeat_fences_publishing_and_retains_resource_indefinitely_while_stop_unknown():
    clock = [0.0]
    authority = ready_authority(3.0, clock=lambda: clock[0])
    permit = authority.acquire("head", "page")
    authority.begin_motion(permit)
    clock[0] = 4.0
    for _ in range(3):
        with pytest.raises(ConsoleError):
            authority.require(permit)
        with pytest.raises(ConsoleError):
            authority.renew(permit)
        with pytest.raises(ConsoleError):
            authority.acquire("arm", "page")
        assert authority.poll()["phase"] == "stopping"
        clock[0] += 1000
    authority.finish_motion(permit)
    assert authority.acquire("arm", "page")


def test_idle_timeout_and_reacquisition_never_revive_old_permit():
    clock = [0.0]
    authority = ready_authority(3.0, clock=lambda: clock[0])
    old = authority.acquire("head", "page")
    clock[0] = 4.0
    new = authority.acquire("head", "page")
    assert new != old
    for operation in (
        authority.require,
        authority.renew,
        authority.release,
        authority.finish_motion,
    ):
        with pytest.raises(ConsoleError):
            operation(old)
    authority.require(new)


def test_old_stop_confirmation_cannot_release_a_new_owner():
    authority = ready_authority(3.0)
    old = authority.acquire("head", "page")
    authority.begin_motion(old)
    authority.request_stop(old)
    authority.finish_motion(old)
    new = authority.acquire("arm", "page")
    with pytest.raises(ConsoleError):
        authority.finish_motion(old)
    assert authority.poll(new)["lease"] == "you"
