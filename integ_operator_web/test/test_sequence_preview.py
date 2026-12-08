import pytest
from integ_operator_web.arm.commands import ArmCommands
from integ_operator_web.arm.console_types import ConsoleError
from test_arm_console import setup  # noqa: F401


def test_preview_includes_final_dwell_and_lists_every_invalid_step(setup):
    console, driver, _ = setup
    console.poses.save('one', [.2, .3])
    steps = [{'name': 'one', 'gear': 'leisure', 'dwell_s': 2},
             {'name': 'one', 'gear': 'leisure', 'dwell_s': 3}]
    result = console.preview_sequence(steps)
    assert result['valid'] and result['total_s'] >= 5
    assert result['steps'][1]['motion_s'] == 0
    assert not driver.sent
    invalid = console.preview_sequence([{'name': 'missing', 'gear': 'leisure'},
                                        {'name': 'one', 'gear': 'invalid'}])
    assert not invalid['valid'] and invalid['total_s'] is None
    assert all(not row['valid'] and row['message'] for row in invalid['steps'])


def test_pose_changes_after_preview_require_another_preview(setup):
    console, driver, _ = setup
    console.poses.save('one', [.2, .3])
    steps = [{'name': 'one', 'gear': 'leisure', 'dwell_s': 0}]
    before = console.preview_sequence(steps)
    console.poses.save('one', [.3, .4], overwrite=True)
    commands = ArmCommands(console, None, None, None, None, lambda: None)
    with pytest.raises(ConsoleError, match='重新预览'):
        commands.command('run_sequence', 's1', {'steps': steps, 'preview_id': before['preview_id']})
    assert not driver.sent
