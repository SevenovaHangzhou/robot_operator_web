"""Exercise launcher → arm page selection without spinning or sending any ROS request."""

from pathlib import Path

import pytest
import rclpy

from integ_operator_web import launcher, node
from integ_operator_web.arm import ros_bridge, ros_vacuum
from integ_operator_web.operators import Operators


SHARE = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('args', [['--vacuum-script', '/old/path'], ['--vacuum']])
def test_legacy_or_abbreviated_option_rejected_before_startup(monkeypatch, args, capsys):
    monkeypatch.setattr(launcher, 'get_package_share_directory', lambda _: str(SHARE))
    monkeypatch.setattr(launcher, 'check_dds', lambda: pytest.fail('unexpected startup'))
    with pytest.raises(SystemExit) as exc:
        launcher.main(['--cpus', '0', *args])
    assert exc.value.code == 2 and args[0] in capsys.readouterr().err


@pytest.mark.parametrize('enabled', [False, True])
def test_only_explicit_ros_option_enables_output(monkeypatch, tmp_path, enabled):
    monkeypatch.setenv('HOME', str(tmp_path))
    script = tmp_path / '.local/bin/vacuum'
    script.parent.mkdir(parents=True)
    script.write_text("raise AssertionError('legacy vacuum script was loaded')\n")
    monkeypatch.setattr(launcher, 'get_package_share_directory', lambda _: str(SHARE))
    monkeypatch.setattr(launcher, 'check_dds', lambda: None)
    monkeypatch.setattr(launcher, 'load_token', lambda: 'test')
    monkeypatch.setattr(launcher, 'parse_cpus', lambda _: set())
    monkeypatch.setattr(launcher.os, 'sched_setaffinity', lambda *_: None)
    monkeypatch.setattr(node, 'main', lambda *args, **kwargs: kwargs['arm'])
    arm = launcher.main(['--cpus', '0'] + (['--vacuum-ros'] if enabled else []))
    assert 'vacuum_script' not in arm

    monkeypatch.setenv('ROS_LOCALHOST_ONLY', '1')
    monkeypatch.setenv('ROS_DOMAIN_ID', '215')
    monkeypatch.setattr(ros_bridge, 'spin_in_background', lambda _: None)
    monkeypatch.setattr(ros_vacuum.RosVacuum, '_run', lambda self: None)
    rclpy.init(args=[])
    try:
        page, *_, bridge = node.arm_page(arm, None, Operators(), None, SHARE / 'web')
        try:
            assert (bridge.pumps is not None) is enabled
            if enabled:
                assert isinstance(page._vacuum, ros_vacuum.RosVacuum)
                assert page._vacuum._pumps is bridge.pumps
                assert not page._vacuum.status()['valid']
            else:
                assert page._vacuum is None
        finally:
            if page._vacuum is not None:
                page._vacuum.close()
            bridge.destroy_node()
    finally:
        rclpy.shutdown()
