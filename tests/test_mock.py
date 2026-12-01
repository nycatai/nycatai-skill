"""本机假服务端 + 调用 nycatai.py 各条路径。不访问任何线上地址。

用法：python -I tests/test_mock.py（在 nycatai-skill 目录下）
"""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time

sys.stdout.reconfigure(encoding='utf-8')
SCRIPT = sys.argv[1] if len(sys.argv) > 1 else str(pathlib.Path(__file__).resolve().parent.parent / 'skills' / 'nycatai' / 'scripts' / 'nycatai.py')
PNG = bytes.fromhex('89504e470d0a1a0a') + b'fake-png'
state = {'polls': {}, 'evil': 0, 'auth_seen_on_img': 0}
PORT = 0


class H(http.server.BaseHTTPRequestHandler):
    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = self.path
        a = self.headers.get('Authorization', '')
        if p.startswith('/img/'):
            if a:
                state['auth_seen_on_img'] += 1
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Content-Length', str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)
            return
        if p == '/evil':
            state['evil'] += 1
            return self._json(200, {})
        if a == 'Bearer sk-redirect':
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{PORT}/evil')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if a not in ('Bearer sk-good', 'Bearer sk-poor'):
            return self._json(401, {'error': {'message': 'invalid token', 'type': 'new_api_error', 'code': 'invalid_api_key'}})
        if p == '/v1/dashboard/billing/subscription':
            return self._json(200, {'hard_limit_usd': 5.0, 'access_until': 1798732800})
        if p == '/v1/dashboard/billing/usage':
            return self._json(200, {'total_usage': 120})
        if p.startswith('/image/v1/images/async/result/'):
            tid = p.rsplit('/', 1)[1]
            n = state['polls'].get(tid, 0) + 1
            state['polls'][tid] = n
            if tid.startswith('task_fail'):
                return self._json(200, {'code': 'success', 'data': {'task_id': tid, 'status': 'failed', 'fail_reason': 'upstream channel error 内容审核未通过'}})
            if tid.startswith('task_slow') or n < 2:
                return self._json(200, {'code': 'success', 'data': {'task_id': tid, 'status': 'processing', 'progress': 'generating', 'data': []}})
            return self._json(200, {'code': 'success', 'data': {'task_id': tid, 'status': 'succeeded', 'data': [{'url': f'http://127.0.0.1:{PORT}/img/{tid}.webp'}]}})
        return self._json(404, {'error': {'message': 'not found'}})

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length) or b'{}')
        a = self.headers.get('Authorization', '')
        if a == 'Bearer sk-poor':
            return self._json(403, {'error': {'message': '用户额度不足, 剩余额度: ¥0.01', 'type': 'new_api_error', 'code': 'insufficient_user_quota'}})
        if a != 'Bearer sk-good':
            return self._json(401, {'error': {'message': 'invalid token', 'code': 'invalid_api_key'}})
        if self.path == '/image/v1/images/async/generations':
            assert body.get('n') == 1, body
            prompt = body.get('prompt', '')
            if prompt == 'bad':
                return self._json(400, {'error': {'message': '该型号不支持 21:9 比例，可选：1:1、3:2、2:3', 'code': 'invalid_request'}})
            if prompt == 'internal':
                return self._json(503, {'error': {'message': 'No available channel for model x under group image (upstream relay)', 'code': 'model_not_found'}})
            kind = {'slow': 'slow', 'fail': 'fail'}.get(prompt, 'ok')
            tid = f'task_{kind}_{time.time_ns() % 10**9}'
            return self._json(200, {'status': 'queued', 'task_id': tid})
        if self.path == '/image/v1/images/generations':
            assert body.get('response_format') == 'url', body
            return self._json(200, {'created': 1, 'data': [{'url': f'http://127.0.0.1:{PORT}/img/sync{i}.png'} for i in range(body.get('n', 1))]})
        return self._json(404, {'error': {'message': 'not found'}})

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

home = tempfile.mkdtemp(prefix='nycatai-home-')
work = tempfile.mkdtemp(prefix='nycatai-work-')
base_env = {k: v for k, v in os.environ.items() if k not in ('NYCATAI_API_KEY', 'PYTHONIOENCODING')}
base_env.update({'HOME': home, 'USERPROFILE': home, 'NYCATAI_BASE_URL': f'http://127.0.0.1:{PORT}'})

results = []


def run(name, args, key=None, stdin=None, expect=None, must=(), must_not=()):
    env = dict(base_env)
    if key:
        env['NYCATAI_API_KEY'] = key
    t0 = time.time()
    p = subprocess.run([sys.executable, '-I', SCRIPT] + args, input=stdin, capture_output=True, env=env, cwd=work)
    out = p.stdout.decode('utf-8', errors='strict')
    err = p.stderr.decode('utf-8', errors='strict')
    ok = (expect is None or p.returncode == expect)
    for m in must:
        ok = ok and (m in out)
    for m in must_not:
        ok = ok and (m not in out) and (m not in err)
    for secret in ('sk-good', 'sk-poor', 'sk-redirect'):
        ok = ok and secret not in out and secret not in err
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} {name}: rc={p.returncode} ({time.time() - t0:.1f}s)")
    if not ok or os.environ.get('SHOW'):
        print('  stdout:', out.replace('\n', '\n          '))
        if err:
            print('  stderr:', err.replace('\n', '\n          '))
    return out


run('无密钥 check', ['check'], expect=2, must=['还没有配置纽猫密钥'])
run('signup', ['signup'], expect=0, must=['/auth/register', '/redeem', '/api-keys', 'login'])
run('login 错误密钥不保存', ['login'], stdin=b'sk-wrong\n', expect=1, must=['无效'])
assert not os.path.exists(os.path.join(home, '.nycatai', 'config.json'))
run('login 管道输入', ['login'], stdin=b'sk-good\n', expect=0, must=['已保存'])
cfg = json.load(open(os.path.join(home, '.nycatai', 'config.json'), encoding='utf-8'))
assert cfg['api_key'] == 'sk-good'
run('check 读文件', ['check'], expect=0, must=['密钥可用', '¥3.80', '到期时间'])
run('image 异步成功', ['image', '橘猫程序员'], expect=0, must=['已提交', '已保存', '.webp', '约 2 小时后失效'])
run('image 两张', ['image', '两只猫', '--n', '2'], expect=0, must=['已保存'])
run('image 同步', ['image', '同步猫', '--sync', '--n', '2'], expect=0, must=['已保存', 'sync1.png'])
out = run('image 慢任务退出码 3', ['image', 'slow', '--wait', '3'], expect=3, must=['result task_slow', '不要重新提交'])
run('image 失败不透传原文', ['image', 'fail'], expect=1, must=['费用自动退还', '内容未通过审核'], must_not=['channel', 'upstream'])
run('image 参数错放行文档提示', ['image', 'bad'], expect=1, must=['该型号不支持 21:9'])
run('image 无可用资源不透传', ['image', 'internal'], expect=1, must=['该型号暂时不可用'], must_not=['channel', 'upstream', 'relay'])
run('环境变量优先 + 额度不足', ['image', 'x'], key='sk-poor', expect=1, must=['额度不足', '/redeem'])
run('张数越界', ['image', 'x', '--n', '5'], expect=1, must=['1 到 4'])
run('不跟随跳转', ['check'], key='sk-redirect', expect=1, must=['HTTP 302'])
assert state['evil'] == 0, '跟随了跳转'
assert state['auth_seen_on_img'] == 0, '下载图片带了密钥'
run('debug 输出到 stderr', ['--debug', 'image', 'internal'], expect=1)
run('logout', ['logout'], expect=0, must=['已删除'])
run('logout 后 check', ['check'], expect=2)

base_env['NYCATAI_BASE_URL'] = 'http://example.com'
run('拒绝非 https 地址', ['check'], key='sk-good', expect=1)

saved = [f for f in os.listdir(os.path.join(work, 'nycatai-images'))]
print('保存的文件：', sorted(saved))
print('全部通过' if all(results) else f'有失败：{results.count(False)} 项')
srv.shutdown()
