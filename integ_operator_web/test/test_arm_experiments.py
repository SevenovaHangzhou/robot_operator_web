"""The browser selects a stored package; it cannot supply motion targets through this command."""
from types import SimpleNamespace
import pytest
from integ_operator_web.arm.commands import ArmCommands


def test_transfer_disabled_and_no_inline_targets():
    page = ArmCommands(object(), None, None, None, None, lambda: receiver)
    receiver = None
    with pytest.raises(ValueError, match='未配置'):
        ArmCommands.command(page, 'run_experiment_package', 'session', {'package_id':'p','request_id':'r'})
    calls = []
    receiver = SimpleNamespace(start=lambda *args: calls.append(args))
    with pytest.raises(ValueError, match='只接受'):
        ArmCommands.command(page, 'run_experiment_package', 'session', {'package_id':'p','request_id':'r','target':{'joint':0}})
    assert not calls
    ArmCommands.command(page, 'run_experiment_package', 'session', {'package_id':'p','request_id':'r'})
    assert calls == [('session','p','r')]


def test_run_sequence_cannot_supply_a_workflow_observer():
    calls = []
    page = SimpleNamespace(console=SimpleNamespace(run_sequence=lambda *a, **kw: calls.append((a,kw))))
    ArmCommands.command(page,'run_sequence','session',{'steps':[], '_workflow':{'passed':True}})
    assert '_workflow' not in calls[0][1]
