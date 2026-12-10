"""Battery Key requests from the arm page: lease and idle gates; the PLC node owns the guards."""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integ_operator_web.arm.commands import ArmCommands
from integ_operator_web.arm.console import ConsoleError


class Console:
    def __init__(self):
        self.state = {"lease": "you", "moving": False, "sequence": None, "enable": {"busy": False}}

    def status(self, _connection):
        return self.state


class Keys:
    def __init__(self):
        self.calls = []

    def request(self, side, action):
        self.calls.append((side, action))
        return {"message": "ok"}


def commands(keys):
    console = Console()
    return ArmCommands(console, None, None, None, None, lambda: None, battery_keys=keys), console


def test_forwards_one_explicit_request_when_holding_the_lease():
    keys = Keys()
    c, _ = commands(keys)
    assert c.command("battery_key", "conn", {"side": "right", "action": "power_off"}) == {
        "message": "ok"
    }
    assert keys.calls == [("right", "power_off")]


@pytest.mark.parametrize(
    "change, code",
    [
        ({"lease": "other"}, "lease_required"),
        ({"moving": True}, "busy"),
        ({"sequence": 3}, "busy"),
        ({"enable": {"busy": True}}, "busy"),
    ],
)
def test_rejects_without_lease_or_while_busy(change, code):
    keys = Keys()
    c, console = commands(keys)
    console.state.update(change)
    with pytest.raises(ConsoleError) as error:
        c.command("battery_key", "conn", {"side": "left", "action": "power_off"})
    assert error.value.code == code
    assert keys.calls == []


def test_unconfigured_battery_keys_are_reported_not_ignored():
    c, _ = commands(None)
    with pytest.raises(ConsoleError) as error:
        c.command("battery_key", "conn", {"side": "left", "action": "replaced"})
    assert error.value.code == "battery_key_unavailable"
