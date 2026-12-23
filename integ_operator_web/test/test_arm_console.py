"""Console admission checks and Robot Model handling with a fake driver. No ROS."""

import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integ_operator_web.arm.console import ArmConsole  # noqa: E402
from integ_operator_web.arm.console_types import ConsoleError, config_from_mapping  # noqa: E402
from integ_operator_web.arm.model import (  # noqa: E402
    ModelError,
    load_arm_model,
    resolve_mesh,
    without_visuals,
)
from integ_operator_web.arm.trajectory import plan_move  # noqa: E402

CONFIG = {
    "gears": {
        "leisure": {
            "label": "休闲",
            "velocity_deg_s": 10,
            "acceleration_deg_s2": 20,
            "jerk_deg_s3": 80,
        },
        "sport": {
            "label": "运动",
            "velocity_deg_s": 30,
            "acceleration_deg_s2": 60,
            "jerk_deg_s3": 240,
        },
    },
    "limit_margin_deg": 2.0,
    "prismatic_limit_margin_mm": 17.0,
    "max_feedback_age_s": 0.2,
    "start_tolerance_deg": 0.5,
    "sample_period_s": 0.01,
    "stop_lead_s": 0.02,
    "start_delay_s": 0.05,
}
JOINTS = ["left_joint1", "left_joint2"]
URDF = """<robot name="r">
  <link name="world"/>
  <link name="mount"><visual><geometry><mesh filename="package://pkg/meshes/mount.stl"/></geometry></visual>
    <collision><geometry><box size="1 1 1"/></geometry></collision></link>
  <link name="l1"/><link name="other"/>
  <link name="l2"><visual><geometry><mesh filename="package://pkg/meshes/l2.stl"/></geometry></visual></link>
  <joint name="fix" type="fixed"><origin xyz="0 0 1" rpy="3.14159265 0 0"/>
    <parent link="world"/><child link="mount"/></joint>
  <joint name="left_joint1" type="revolute"><parent link="mount"/><child link="l1"/>
    <limit lower="-1.0" upper="1.0" velocity="1.3" effort="1"/></joint>
  <joint name="left_joint2" type="revolute"><parent link="l1"/><child link="l2"/>
    <limit lower="-0.5" upper="2.0" velocity="0.1" effort="1"/></joint>
  <joint name="right" type="revolute"><parent link="world"/><child link="other"/>
    <limit lower="-1" upper="1" velocity="1" effort="1"/></joint>
  <ros2_control name="x" type="system"/>
</robot>"""


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Driver:
    def __init__(self):
        self.sent = []
        self.starts = []
        self.cancelled = 0

    def send(self, joints, points, done, start, *, start_delay=0.0, takeover_deadline=None):
        self.sent.append((tuple(joints), list(points), done))
        self.starts.append(start)
        return start

    def cancel(self):
        self.cancelled += 1


@pytest.fixture
def setup():
    clock, driver = Clock(), Driver()
    console = ArmConsole(
        config_from_mapping(CONFIG), "left_arm_jtc", driver, clock=clock
    )
    console.set_model(load_arm_model(URDF, JOINTS))
    console.update(
        positions={"left_joint1": 0.0, "left_joint2": 0.2},
        feedback_at=clock.now,
        enable_state="ENABLED",
        enable_at=clock.now,
        controller_active=True,
        controller_at=clock.now,
        capability={"topic": "/x"},
        mock=True,
    )
    # This fixture has a synchronous fake controller; live startup uses ArmReadback.
    console.idle_probe = lambda _since: True
    console.acquire("s1")
    return console, driver, clock


def test_vacuum_pressure_is_independent_and_expires_without_motion_effects(setup):
    console, driver, clock = setup
    assert all(not sample["valid"] for sample in console.status("s1")["vacuum_pressure"].values())
    console.update_vacuum_pressure("left", -42.3, True)
    console.update_vacuum_pressure("right", -0.8, True)
    readings = console.status("s1")["vacuum_pressure"]
    assert readings["left"]["pressure_kpa"] == -42.3
    assert readings["right"]["pressure_kpa"] == -0.8
    clock.now += 0.8
    console.update_vacuum_pressure("right", -10.0, True)
    clock.now += 0.3
    readings = console.status("s1")["vacuum_pressure"]
    assert readings["left"] == {
        "pressure_kpa": None, "valid": False, "error": "stale", "unit": "kPa"
    }
    assert readings["right"]["pressure_kpa"] == -10.0
    console.update_vacuum_pressure("left", 0.0, True)
    assert console.status("s1")["vacuum_pressure"]["left"]["valid"]
    assert not driver.sent
    assert driver.cancelled == 0


@pytest.mark.parametrize("pressure,valid,error,unit,expected", [
    (-1.0, False, "modbus_timeout", "kPa", "modbus_timeout"),
    (float("nan"), True, "", "kPa", "non_finite"),
    (float("inf"), True, "", "kPa", "non_finite"),
    (-1.0, True, "", "MPa", "invalid_unit"),
])
def test_vacuum_pressure_invalid_samples_hide_previous_number(setup, pressure, valid, error, unit, expected):
    console, _, _ = setup
    console.update_vacuum_pressure("left", -50.0, True)
    console.update_vacuum_pressure("left", pressure, valid, error, unit)
    sample = console.status("s1")["vacuum_pressure"]["left"]
    assert sample["pressure_kpa"] is None
    assert not sample["valid"]
    assert sample["error"] == expected


def test_browser_view_shows_the_whole_robot_and_names_the_arm_links():
    model = load_arm_model(URDF, JOINTS)
    robot = ET.fromstring(model.browser_urdf)
    assert model.root_link == "mount"
    assert model.arm_links == ("l1", "l2")
    assert {j.get("name") for j in robot.findall("joint")} == {"fix", *JOINTS, "right"}
    assert {link.get("name") for link in robot.findall("link")} == {
        "world",
        "mount",
        "l1",
        "other",
        "l2",
    }
    assert sorted(m.get("filename") for m in robot.iter("mesh")) == [
        "/mesh/pkg/meshes/l2.stl",
        "/mesh/pkg/meshes/mount.stl",
    ]
    assert robot.find(".//collision") is None and robot.find("ros2_control") is None
    with pytest.raises(ModelError, match="missing"):
        load_arm_model(URDF, ["left_joint9"])


def test_hidden_view_links_lose_only_their_visuals():
    view = without_visuals(load_arm_model(URDF, JOINTS).browser_urdf, ["mount"])
    robot = ET.fromstring(view)
    assert "mount" in {link.get("name") for link in robot.findall("link")}
    assert [m.get("filename") for m in robot.iter("mesh")] == ["/mesh/pkg/meshes/l2.stl"]
    with pytest.raises(ModelError, match="hidden view links missing"):
        without_visuals(view, ["mid360_Link"])


def test_package_config_hides_the_head_sensor_shells():
    path = Path(__file__).resolve().parents[1] / "config/arm.yaml"
    config = config_from_mapping(yaml.safe_load(path.read_text()))
    assert config.hidden_view_links == ("mid360_Link", "Leye_link", "Reye_Link")


def test_mesh_resolution_stays_inside_the_package_share(tmp_path):
    (tmp_path / "meshes").mkdir()
    (tmp_path / "meshes/a.stl").write_bytes(b"solid")
    (tmp_path / "secret.txt").write_text("x")
    lookup = {"pkg": str(tmp_path)}.__getitem__
    assert resolve_mesh("pkg/meshes/a.stl", lookup) == (tmp_path / "meshes/a.stl").resolve()
    for bad in ("pkg/../secret.txt", "pkg/secret.txt", "nopkg/meshes/a.stl", "pkg"):
        assert resolve_mesh(bad, lookup) is None


def test_execute_sends_a_synchronised_trajectory_from_the_measured_pose(setup):
    console, driver, _ = setup
    result = console.execute("s1", {"left_joint1": 0.5, "left_joint2": 0.2}, "sport")
    joints, points, _ = driver.sent[0]
    assert joints == tuple(JOINTS)
    assert points[0].positions == (0.0, 0.2) and points[0].time == 0.0
    assert points[-1].positions == pytest.approx((0.5, 0.2))
    assert result["duration_s"] == pytest.approx(points[-1].time)
    with pytest.raises(ConsoleError, match="尚未结束"):
        console.execute("s1", {"left_joint1": 0.1, "left_joint2": 0.2}, "sport")


def test_model_velocity_caps_the_gear_for_moving_joints(setup):
    console, driver, _ = setup
    console.execute("s1", {"left_joint1": 0.0, "left_joint2": 1.2}, "sport")
    points = driver.sent[0][1]
    assert max(abs(p.velocities[1]) for p in points) <= 0.1 + 1e-9  # model limit < 30 deg/s


@pytest.mark.parametrize(
    "change,message",
    [
        ({"enable_state": "IDLE"}, "未使能"),
        ({"controller_active": False}, "未激活"),
        ({"capability": None}, "能力"),
    ],
)
def test_execute_requires_enable_controller_and_capability(setup, change, message):
    console, driver, _ = setup
    console.update(**change)
    with pytest.raises(ConsoleError, match=message):
        console.execute("s1", {"left_joint1": 0.5, "left_joint2": 0.2}, "sport")
    assert not driver.sent


def test_execute_rejects_stale_feedback_lease_and_out_of_range_targets(setup):
    console, driver, clock = setup
    with pytest.raises(ConsoleError, match="超出允许范围"):
        console.execute(
            "s1", {"left_joint1": 1.0, "left_joint2": 0.2}, "sport"
        )  # within the model-limit margin
    with pytest.raises(ConsoleError, match="全部受控关节"):
        console.execute("s1", {"left_joint1": 0.5}, "sport")
    with pytest.raises(ConsoleError, match="控制权"):
        console.execute("s2", {"left_joint1": 0.5, "left_joint2": 0.2}, "sport")
    clock.now += 0.5
    console.touch("s1")
    with pytest.raises(ConsoleError, match="反馈超时"):
        console.execute("s1", {"left_joint1": 0.5, "left_joint2": 0.2}, "sport")
    assert not driver.sent


def test_lease_expires_without_status_stream(setup):
    console, _, clock = setup
    with pytest.raises(ConsoleError, match="已持有双臂控制权"):
        console.acquire("s2")
    clock.now += 5.0
    console.acquire("s2")
    assert console.status("s2")["lease"] == "you"


def test_stop_joins_the_running_motion_and_reports_the_result(setup):
    console, driver, clock = setup
    console.update(enable_at=clock.now + 10, controller_at=clock.now + 10)
    console.execute("s1", {"left_joint1": 0.8, "left_joint2": 0.2}, "sport")
    move_done = driver.sent[0][2]
    clock.now += 1.0
    console.update(feedback_at=clock.now)
    assert console.stop()["stopping"] is True
    _, stop_points, stop_done = driver.sent[1]
    # Same timeline as the move (start delay 0.05 s). The stop starts one sample in
    # the past on the move's own points; braking starts 0.02 s ahead of now.
    assert driver.starts == [pytest.approx(100.05)] * 2
    now, cut = 1.0 - 0.05, 1.0 - 0.05 + 0.02
    assert stop_points[0].time <= now - 0.01 + 1e-9
    times = [point.time for point in stop_points]
    assert all(b > a for a, b in zip(times, times[1:]))
    console_plan = console._execution  # noqa: SLF001 - white-box check of the joined line
    for point in stop_points:
        if point.time < cut - 1e-9:
            reference = plan_move((0.0, 0.2), (0.8, 0.2), console.config.gear("sport").limits)
            assert point.positions[0] == pytest.approx(reference.state(point.time).positions[0])
    assert console_plan.kind == "stop"
    assert any(abs(point.time - cut) < 1e-9 for point in stop_points)
    assert stop_points[-1].velocities == (0.0, 0.0)
    move_done(False, "preempted")  # superseded: ignored
    assert console.status("s1")["moving"]["kind"] == "stop"
    stop_done(True, "")
    assert console.status("s1")["moving"] is None
    assert console.status("s1")["last_result"] == "已停止"


def test_delayed_move_stamp_is_used_by_status_and_stop(setup):
    console, driver, clock = setup
    original_send = driver.send
    delays = []

    def delayed_send(joints, points, done, start, *, start_delay=0.0, takeover_deadline=None):
        delays.append(start_delay)
        if start_delay:
            clock.now += 0.08
            start = clock.now + start_delay
        return original_send(joints, points, done, start, start_delay=start_delay)

    driver.send = delayed_send
    console.execute("s1", {"left_joint1": 0.8, "left_joint2": 0.2}, "sport")
    assert len(driver.sent[0][1]) <= 32
    assert console.status("s1")["moving"]["elapsed_s"] == 0.0
    clock.now = 100.63
    console.update(feedback_at=clock.now)
    assert console.status("s1")["moving"]["elapsed_s"] == pytest.approx(0.5)
    console.stop()
    assert delays == [0.05, 0.0]
    assert driver.starts == [pytest.approx(100.13)] * 2


def test_failed_stop_falls_back_to_controller_hold(setup):
    console, driver, clock = setup
    console.execute("s1", {"left_joint1": 0.8, "left_joint2": 0.2}, "sport")
    clock.now += 0.5
    console.stop()
    driver.sent[1][2](False, "rejected")
    assert driver.cancelled == 1


def test_mesh_lookup_accepts_symlink_installed_meshes(tmp_path):
    source = tmp_path / "src/meshes"
    source.mkdir(parents=True)
    (source / "a.stl").write_bytes(b"solid a")
    share = tmp_path / "install/share/pkg/meshes"
    share.mkdir(parents=True)
    (share / "a.stl").symlink_to(source / "a.stl")  # what colcon --symlink-install produces

    def lookup(_package):
        return tmp_path / "install/share/pkg"

    found = resolve_mesh("pkg/meshes/a.stl", lookup)
    assert found is not None and found.read_bytes() == b"solid a"
    assert resolve_mesh("pkg/../src/meshes/a.stl", lookup) is None


def test_mixed_joint_units_keep_metres_in_trajectory(setup):
    console, driver, _ = setup
    # Change the second joint to a linear joint, keeping the same controlled names.
    mixed = URDF.replace('name="left_joint2" type="revolute"',
                         'name="left_joint2" type="prismatic"')
    console.model = load_arm_model(mixed, JOINTS)
    from dataclasses import replace
    from integ_operator_web.arm.trajectory import Limits
    console.config = replace(console.config, gears=tuple(
        replace(g, prismatic_limits=Limits(.03, .06, .24)) for g in console.config.gears))
    info = console.static_info()
    assert [j["kind"] for j in info["joints"]] == ["revolute", "prismatic"]
    target = {"left_joint1": 0.0, "left_joint2": 0.3}
    preview = console.preview(target, "leisure")
    assert preview["max_delta_deg"] == 0.0
    assert preview["max_delta_mm"] == pytest.approx(100.0)
    console.execute("s1", target, "leisure")
    assert driver.sent[-1][1][-1].positions == pytest.approx((0.0, 0.3))
    with pytest.raises(ConsoleError, match="mm"):
        console._check_target({"left_joint1": 0.0, "left_joint2": 300.0})


def test_upstream_lift_is_included_in_preview_with_arms_first():
    model_xml = URDF.replace('name="fix" type="fixed"', 'name="fix" type="prismatic"').replace(
        '<parent link="world"/><child link="mount"/></joint>',
        '<parent link="world"/><child link="mount"/>'
        '<limit lower="-1.05" upper="0" velocity="0.1666" effort="10"/></joint>')
    model = load_arm_model(model_xml, JOINTS + ["fix"])
    assert model.root_link == "world"
    assert set(model.arm_links) == {"mount", "l1", "l2"}
    assert "other" not in model.arm_links
    assert load_arm_model(model_xml, ["fix"] + JOINTS).arm_links == model.arm_links


def test_prismatic_margin_is_millimetres_not_degrees(setup):
    console, _, _ = setup
    mixed = URDF.replace('name="left_joint2" type="revolute"', 'name="left_joint2" type="prismatic"')
    mixed = mixed.replace('lower="-0.5" upper="2.0" velocity="0.1"', 'lower="-1.05" upper="0" velocity="0.1"')
    console.model = load_arm_model(mixed, JOINTS)
    (r_lo, r_hi), (p_lo, p_hi) = console.bounds()
    assert (r_lo, r_hi) == pytest.approx((-1.0 + math.radians(2.0), 1.0 - math.radians(2.0)))
    assert (p_lo, p_hi) == pytest.approx((-1.05 + 0.017, -0.017))
