"""Authenticated, read-only deployment facts. No command methods are invoked."""

import os
import time


def console_diagnostics(pages, binding):
    result = {'schema_version': 1, 'time': time.time(), 'binding': list(binding[:2]),
              'release': os.environ.get('OPERATOR_WEB_RELEASE_ID', ''), 'checks': []}
    checks = result['checks']
    for page in pages:
        if hasattr(page, '_feed') and hasattr(page, 'snapshot'):
            snapshot = page.snapshot()
            result['status'] = {key: snapshot.get(key) for key in ('state', 'data_quality', 'ages', 'readiness')}
            for role, value in snapshot.get('data_quality', {}).get('roles', {}).items():
                if value['state'] != 'valid':
                    checks.append({'code': 'role_' + role, 'level': 'info', 'message': value['state']})
        if getattr(page, 'entry', None) == 'arm':
            console = page.console
            result['arm'] = {key: value for key, value in console.status('').items() if key in (
                'scope', 'control_mode', 'control_authority', 'feedback_fresh', 'motion_ready',
                'not_ready_reason', 'enable', 'controller', 'mock')}
            model = console.model
            result['identity'] = None if model is None else {
                'robot_id': console.robot_id, 'model_sha256': model.source_sha256,
                'joints': [{'name': j.name, 'kind': j.kind, 'unit': 'm' if j.prismatic else 'rad'}
                           for j in model.joints],
            }
            result['vacuum_control_configured'] = page._vacuum is not None
            if not console.robot_id:
                checks.append({'code': 'robot_id_unset', 'level': 'warning', 'message': '未配置 --robot-id，机器标识未知'})
            if page._vacuum is None:
                checks.append({'code': 'vacuum_unconfigured', 'level': 'info', 'message': '未启用 ROS 真空控制'})
    return result
