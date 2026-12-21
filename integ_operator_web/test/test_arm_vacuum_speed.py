import pytest

from integ_operator_web.arm.commands import ArmCommands
from integ_operator_web.arm.console_types import ConsoleError


class Console:
    def status(self, connection):
        return {"lease": "you", "moving": False, "sequence": False, "enable": {"busy": False}}


class Vacuum:
    def __init__(self):
        self.calls = []

    def set_speed(self, pump, voltage):
        self.calls.append((pump, voltage))
        return {"vacuum": {"speeds": {}}, "message": "verified"}


def test_speed_command_reuses_operator_lease_and_sends_both_pumps():
    vacuum = Vacuum()
    commands = ArmCommands(Console(), None, None, None, vacuum, lambda: None)
    assert commands.command("vacuum_speed", "operator", {"pump": "left", "voltage": 2.5})["message"] == "verified"
    assert commands.command("vacuum_speed", "operator", {"pump": "right", "voltage": 1.0})["message"] == "verified"
    assert vacuum.calls == [("left", 2.5), ("right", 1.0)]


def test_speed_command_requires_lease():
    class NoLease(Console):
        def status(self, connection):
            return {"lease": "other", "moving": False, "sequence": False, "enable": {"busy": False}}

    commands = ArmCommands(NoLease(), None, None, None, Vacuum(), lambda: None)
    with pytest.raises(ConsoleError) as error:
        commands.command("vacuum_speed", "operator", {"pump": "left", "voltage": 2.5})
    assert error.value.code == "lease_required"
