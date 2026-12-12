from pathlib import Path
import sys
from types import SimpleNamespace as NS

from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integ_operator_web.arm.rolling_rejection import RollingRejections


def report(**changes):
    values = dict(
        epoch=7,
        sequence=2,
        result=6,
        joint="left_joint2",
        axis=1,
        segment=3,
        start_ns=60_000_000,
        end_ns=80_000_000,
        quantity="acceleration_positive",
        value=1.1,
        limit=1.0,
    )
    values.update(changes)
    return DiagnosticArray(
        status=[
            DiagnosticStatus(
                name="/rolling/rejection",
                values=[KeyValue(key=k, value=str(v)) for k, v in values.items()],
            )
        ]
    )


@pytest.mark.parametrize(
    "bad", [{}, {"axis": 14}, {"value": "nan"}, {"quantity": "guess"}, {"start_ns": 80_000_000}]
)
def test_rejection_evidence_is_validated_and_matched_to_exact_public_state(bad):
    rejection = RollingRejections(NS(create_subscription=lambda *a, **kw: None), "rolling", None)
    rejection.receive(report(**bad))
    state = dict(epoch=7, last_sequence=2, last_result=6)
    names = ["left_joint1", "left_joint2"]
    evidence = rejection.matching(state, names)
    if bad:
        assert evidence is None
        return
    assert evidence["source"] == "controller_admission" and evidence["value"] == 1.1
    for key in ("epoch", "last_sequence", "last_result"):
        assert rejection.matching({**state, key: state[key] + 1}, names) is None
    assert rejection.matching(state, list(reversed(names))) is None
    rejection.received_at -= 3.0
    assert rejection.matching(state, names) is None


@pytest.mark.parametrize(
    "reason", ["snapshot_stale", "state_not_running", "epoch_changed", "snapshot_publish_failed",
               "hold_not_published", "point_view_allocation", "queued_worker_failed", "queued_source_capacity",
               "queued_candidate_failed", "queued_commit_failed", "queued_input_overflow", "queued_epoch_changed"]
)
def test_admission_reason_survives_only_the_matching_sequence(reason):
    rejection = RollingRejections(NS(create_subscription=lambda *a, **kw: None), "rolling", None)
    message = DiagnosticArray(
        status=[
            DiagnosticStatus(
                name="/rolling/rejection",
                values=[
                    KeyValue(key=k, value=str(v))
                    for k, v in dict(epoch=7, sequence=5, result=9, reason=reason).items()
                ],
            )
        ]
    )
    rejection.receive(message)
    state = dict(epoch=7, last_sequence=5, last_result=9)
    from integ_operator_web.cartesian.failure import describe
    evidence = rejection.matching(state, [])
    assert evidence["reason"] == reason
    assert describe(evidence)
    assert rejection.matching({**state, "last_sequence": 6}, []) is None


def test_lift_rejection_axis_14_is_matched_against_15_axis_runtime_order():
    rejection = RollingRejections(NS(create_subscription=lambda *a, **kw: None), 'rolling', None)
    names = [f'axis{i}' for i in range(14)] + ['lift']
    rejection.receive(report(axis=14, joint='lift', quantity='velocity_positive', value=.005, limit=.004))
    state = dict(epoch=7, last_sequence=2, last_result=6)
    assert rejection.matching(state, names)['joint'] == 'lift'
    assert rejection.matching(state, names[:-1]) is None
