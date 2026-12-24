"""Command acceptance and terminal outcomes stay distinct, including late callbacks."""

from concurrent.futures import Future
import asyncio
from types import SimpleNamespace

from integ_operator_web.audit import AuditLog, CURRENT_OPERATION, Operation
from integ_operator_web.head.execution import HeadExecution
from integ_operator_web.runtime.transport import command_reply


def test_head_result_is_not_inferred_from_acceptance_and_old_result_cannot_replace_new():
    clock = [10.0]
    execution = HeadExecution(lambda: clock[0])
    first, second = Future(), Future()
    execution.submit(lambda _: first, [0.1], {'head': 0.1}, 'move')
    assert execution.snapshot()['state'] == 'executing'
    execution.submit(lambda _: second, [0.0], {'head': 0.0}, 'hold')
    first.set_result({'state': 'cancelled', 'message': 'cancelled'})
    assert execution.snapshot()['state'] == 'executing'
    second.set_result({'state': 'succeeded', 'message': 'held'})
    assert execution.snapshot()['state'] == 'succeeded'


def test_head_lost_result_remains_unknown_and_audit_preserves_identity():
    audit = AuditLog(None)
    operation = Operation(audit, 'head_move', {'target': {'head': 0.2}}, request_id=42)
    token = CURRENT_OPERATION.set(operation)
    future = Future()
    try:
        execution = HeadExecution(lambda: 10)
        execution.submit(lambda _: future, [0.2], {'head': 0.2}, 'move')
    finally:
        CURRENT_OPERATION.reset(token)
    operation.reply({'ok': True})
    assert [e['phase'] for e in audit.recent()] == ['requested', 'accepted']
    future.set_exception(ConnectionError('result unavailable'))
    events = audit.recent()
    assert events[-1]['phase'] == 'unknown'
    assert {e['operation_id'] for e in events} == {operation.id}
    assert all(e['request_id'] == 42 for e in events)


def test_audit_retains_mode_and_output_without_credentials_or_legacy_payloads():
    audit = AuditLog(None)
    args = {'mode': 'rolling', 'output': 'left', 'enabled': True, 'expected': False}
    audit.record('example', {**args, 'token': 'secret', 'cookie': 'secret',
                             'steps': [{'name': 'a'}], 'package_id': 'obsolete'}, ok=True)
    assert audit.recent()[0]['args'] == args
    for i in range(205): audit.record('sample', {'name': str(i)}, ok=True)
    assert len(audit.recent()) == 200


def test_immediate_result_is_not_followed_by_an_accepted_event():
    audit = AuditLog(None)
    operation = Operation(audit, 'move', {}).defer()
    operation.finish('succeeded')
    operation.reply({'ok': True})
    assert [event['phase'] for event in audit.recent()] == ['requested', 'succeeded']


def test_unexpected_command_exception_returns_unknown_without_retry():
    audit, sent, calls = AuditLog(None), [], []
    async def send(reply):
        sent.append(reply)
    def command(*args):
        calls.append(args)
        raise RuntimeError('backend unavailable')
    asyncio.run(command_reply(SimpleNamespace(send_json=send), SimpleNamespace(command=command),
                              '{"type":"move","id":1}', 'connection', 'session', '', audit, 'arm_', ()))
    assert len(calls) == 1 and sent[0]['error'] == 'operation_unknown'
    assert audit.recent()[-1]['phase'] == 'unknown'
