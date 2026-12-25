"""Mixed radian/metre trajectories must respect explicitly configured linear limits."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_arm_console import setup  # noqa: F401
from integ_operator_web.arm.console_types import ConsoleError, config_from_mapping
from integ_operator_web.arm.trajectory import Limits, plan_move, plan_stop


def test_linear_axis_and_stop_keep_metre_limits(setup):
    console, _, _ = setup
    joints = list(console.model.joints)
    joints[1] = replace(joints[1], kind='prismatic', velocity=.1666)
    console.model = SimpleNamespace(joints=joints)
    gear = replace(console.config.gears[0], prismatic_limits=Limits(.03, .06, .24))
    bounds = console._limits(gear, (0., 0.), (.6, .3))
    plan = plan_move((0., 0.), (.6, .3), bounds)
    for trajectory in (plan, plan_stop(plan, plan.duration*.3, bounds)):
        for i in range(501):
            state = trajectory.state(trajectory.duration*i/500)
            assert abs(state.velocities[1]) <= .03+1e-10
            assert abs(state.accelerations[1]) <= .06+1e-10
        assert max(abs(jerk*trajectory.direction[1])
                   for _, jerk in trajectory.profile.segments) <= .24+1e-10


def test_moving_linear_axis_requires_units_but_stationary_does_not(setup):
    console, _, _ = setup
    joints = list(console.model.joints)
    joints[1] = replace(joints[1], kind='prismatic')
    console.model = SimpleNamespace(joints=joints)
    gear = console.config.gears[0]
    console._limits(gear, (0., 0.), (.2, 0.))
    with pytest.raises(ConsoleError, match='米制'):
        console._limits(gear, (0., 0.), (.2, .1))


def test_lift_profile_has_speed_and_acceleration_without_jerk():
    path = Path(__file__).resolve().parents[1] / "config/arm.yaml"
    config = config_from_mapping(yaml.safe_load(path.read_text()))
    assert all(gear.prismatic_limits is not None for gear in config.gears)
    assert all(gear.prismatic_limits.jerk is None for gear in config.gears)
    assert config.gear("sport").prismatic_limits.velocity == pytest.approx(0.1666)
    assert config.gear("sport").prismatic_limits.acceleration == pytest.approx(0.4)


def test_pure_lift_uses_metric_speed_instead_of_angular_gear(setup):
    console, _, _ = setup
    joints = list(console.model.joints)
    joints[1] = replace(joints[1], kind='prismatic', velocity=.1666)
    console.model = SimpleNamespace(joints=joints)
    gear = replace(console.config.gears[0], prismatic_limits=Limits(.1666, .4, None))
    limits = console._limits(gear, (0., 0.), (0., .3))
    assert limits.velocity == pytest.approx(.1666)
    assert limits.acceleration == pytest.approx(.4)
    assert limits.jerk == pytest.approx(gear.limits.jerk)
