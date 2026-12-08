import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from tools.check_console_deployment import offline, online


class ConsoleDeploymentTest(unittest.TestCase):
    def test_mapping_checks_distinguish_missing_and_wrong_joint_without_motion(self):
        with TemporaryDirectory() as root:
            config, model = Path(root) / 'operator.yaml', Path(root) / 'model.urdf'
            model.write_text('<robot name="test"><joint name="axis" type="prismatic"/></robot>')
            config.write_text(json.dumps({'integ_operator_web': {'ros__parameters': {
                'bind_host': '127.0.0.1', 'port': 18213,
                'status_joint_updown': 'axis', 'status_joint_head_yaw': 'missing'}}}))
            result = offline(SimpleNamespace(config=config, model=model, view_mesh_cache=None))
            checks = {row['code']: row for row in result['checks']}
            self.assertEqual(checks['updown']['level'], 'ok')
            self.assertEqual(checks['head_yaw']['level'], 'error')
            self.assertEqual(checks['head_pitch']['message'], '未配置映射')

    def test_online_rejects_credentials_in_url_before_reading_token_or_connecting(self):
        with self.assertRaises(ValueError):
            online('http://user:password@127.0.0.1/', None)
