#!/usr/bin/env python3
"""Check deployment files or query the console's read-only diagnostics. Never controls hardware."""

import argparse
import hashlib
from http.cookiejar import CookieJar
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
import xml.etree.ElementTree as ET


def online(url, token_file):
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('URL 必须为不含凭据或查询参数的 HTTP(S) 地址')
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    base = url.rstrip('/')
    token = token_file.read_text().strip()
    request = Request(base + '/api/login', data=json.dumps({'token': token}).encode(),
                      headers={'Content-Type': 'application/json'})
    with opener.open(request, timeout=10):
        pass
    try:
        with opener.open(base + '/api/diagnostics', timeout=10) as response:
            return json.load(response)
    finally:
        with opener.open(Request(base + '/api/logout', data=b''), timeout=10):
            pass


def offline(args):
    import yaml
    document = yaml.safe_load(args.config.read_text())
    values = document['integ_operator_web']['ros__parameters']
    checks = []
    for key in ('bind_host', 'port'):
        checks.append({'code': key, 'value': values.get(key),
                       'message': '请同时核对启动参数覆盖值' if key in values else '配置文件未提供，需核对启动参数'})
    joints = None
    if args.model:
        text = args.model.read_bytes()
        model = ET.fromstring(text)
        joints = {joint.get('name') for joint in model.findall('joint')}
        checks.append({'code': 'model_sha256', 'value': hashlib.sha256(text).hexdigest()})
    for role in ('updown', 'head_yaw', 'head_pitch', 'steer1', 'steer2', 'steer3', 'steer4'):
        name = values.get('status_joint_' + role)
        checks.append({'code': role, 'value': name, 'level': 'info' if not name else
                       'error' if joints is not None and name not in joints else 'ok',
                       'message': '未配置映射' if not name else '已配置'})
    if args.view_mesh_cache:
        if not args.model or not args.model_share:
            raise ValueError('验证显示缓存需要 --model 和 --model-share')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'integ_operator_web'))
        from integ_operator_web.view_meshes import ViewMeshes
        def lookup(uri):
            package, _, relative = uri.partition('/')
            if package != 'robot_description':
                raise ValueError('需要显式提供其他模型包的解析路径：' + package)
            return args.model_share / relative
        cache = ViewMeshes(args.view_mesh_cache, args.model, lookup)
        checks.append({'code': 'display_cache', 'level': 'ok', 'version': cache.version})
    return {'schema_version': 1, 'mode': 'offline', 'checks': checks,
            'note': '文件检查不证明现场接口、设备状态或运动功能正常'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--url')
    mode.add_argument('--config', type=Path)
    parser.add_argument('--token-file', type=Path)
    parser.add_argument('--model', type=Path)
    parser.add_argument('--model-share', type=Path)
    parser.add_argument('--view-mesh-cache', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.url and not args.token_file:
        parser.error('--url 需要 --token-file；令牌不会写入输出')
    try:
        result = online(args.url, args.token_file) if args.url else offline(args)
    except Exception as exc:
        print(json.dumps({'error': type(exc).__name__, 'message': str(exc)}, ensure_ascii=False))
        return 1
    text = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end='')
    return int(any(check.get('level') == 'error' for check in result.get('checks', [])))


if __name__ == '__main__':
    raise SystemExit(main())
