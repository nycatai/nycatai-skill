"""本机假服务端 + 调用 nycatai.py 各条路径。不访问任何线上地址。

用法：python -I tests/test_mock.py（在 nycatai-skill 目录下）
"""
import base64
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
state = {'polls': {}, 'evil': 0, 'auth_seen_on_img': 0, 'video_bodies': [], 'uploads': 0, 'chat_bodies': [], 'edit_forms': [], 'catalog_hits': 0}
MP4 = b'\x00\x00\x00\x18ftypmp42fake-mp4'
PRICING = {
    'success': True,
    'group_ratio': {'codex': 0.13, 'video': 1, 'image': 1, 'qa': 1, 'claude': 0.3},
    'usable_group': {
        'codex': '换算为0.13r=1刀，价格最低、响应最快。不限制客户端 baseurl：https://api.nycatai.com/codex',
        'claude': '换算为0.3r=1刀，混合来源 baseurl：https://api.nycatai.com/claude',
        'video': '特价视频组：按秒 + 按条多档  baseurl：https://api.nycatai.com/video',
        'image': '生图专用  baseurl：https://api.nycatai.com/image',
        'qa': 'QA 内部专用（勿对外）',
        'default': '',
    },
    'data': [
        {'model_name': 'gpt-5.6-sol', 'quota_type': 0, 'model_ratio': 2.5, 'completion_ratio': 6, 'enable_groups': ['codex'], 'supported_endpoint_types': ['openai']},
        {'model_name': 'claude-sonnet-5-5', 'quota_type': 0, 'model_ratio': 1, 'completion_ratio': 5, 'enable_groups': ['claude'], 'supported_endpoint_types': ['anthropic', 'openai']},
        {'model_name': 'gpt-image-2.6-flare-1k', 'quota_type': 1, 'model_price': 0.03, 'enable_groups': ['codex', 'image'], 'supported_endpoint_types': ['openai'], 'billing_unit': 'call'},
        {'model_name': 'az-gpt-image-2', 'quota_type': 1, 'model_price': 0.15, 'enable_groups': ['codex', 'image'], 'supported_endpoint_types': ['openai'], 'billing_unit': 'call', 'billing_mode': 'tiered_expr'},
        {'model_name': 'minimax-h3-768p-lite', 'quota_type': 1, 'model_price': 0.065, 'enable_groups': ['video'], 'supported_endpoint_types': ['openai-video'], 'billing_unit': 'second'},
        {'model_name': 'sd-2.0-720p', 'quota_type': 1, 'model_price': 0.28, 'enable_groups': ['video'], 'supported_endpoint_types': ['openai-video'], 'billing_unit': 'second'},
        {'model_name': 'seedance-2.0-tj1', 'quota_type': 1, 'model_price': 1.1, 'enable_groups': ['video'], 'supported_endpoint_types': ['openai-video'], 'billing_unit': 'call'},
        {'model_name': 'wan-3.0-720p', 'quota_type': 1, 'model_price': 0.5, 'enable_groups': ['video'], 'supported_endpoint_types': ['openai-video'], 'billing_unit': 'second'},
        {'model_name': 'sd-2.0-720p-pro', 'quota_type': 0, 'model_ratio': 17.02, 'enable_groups': ['video'], 'supported_endpoint_types': ['openai-video'], 'billing_unit': 'token'},
        {'model_name': 'qa-fake', 'quota_type': 0, 'model_ratio': 1, 'enable_groups': ['qa'], 'supported_endpoint_types': ['openai']},
    ],
}
PORT = 0
VIDEO_CATALOG = {'skus': [
    {'model': 'sd-2.0-720p', 'caps': {'lock_face': {'allowed': None, 'default_with_images': True}}},
    {'model': 'sd-2.0-720p-pro', 'caps': {'lock_face': {'allowed': False, 'default_with_images': False}}},
    {'model': 'minimax-h3-768p-lite', 'caps': {'lock_face': {'allowed': False, 'default_with_images': False}}},
]}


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
        if p == '/video-catalog.json':
            state['catalog_hits'] += 1
            return self._json(200, VIDEO_CATALOG)
        if p == '/api/pricing':
            if a:
                state['auth_seen_on_img'] += 1
            return self._json(200, PRICING)
        if p.startswith('/cdn/'):
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', str(len(MP4)))
            self.end_headers()
            self.wfile.write(MP4)
            return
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
        if p.startswith('/video/v1/videos/'):
            rest = p[len('/video/v1/videos/'):]
            if rest.endswith('/content'):
                tid = rest[:-len('/content')]
                if tid.startswith('vtask_broken'):
                    return self._json(200, {'error': {'message': 'not ready'}})
                self.send_response(302)
                self.send_header('Location', f'/cdn/{tid}.mp4')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            tid = rest
            if tid.startswith('vtask_fail'):
                return self._json(200, {'id': tid, 'status': 'failed', 'error': {'message': '内容未通过审核'}})
            if tid.startswith('vtask_internal'):
                return self._json(200, {'id': tid, 'status': 'failed', 'error': {'message': 'upstream channel 42 relay timeout'}})
            if tid.startswith('vtask_slow'):
                return self._json(200, {'id': tid, 'status': 'in_progress', 'progress': 30})
            if tid.startswith('vtask_gone'):
                return self._json(404, {'error': {'message': 'task not found'}})
            return self._json(200, {'id': tid, 'status': 'completed', 'progress': 100})
        return self._json(404, {'error': {'message': 'not found'}})

    def _sse(self, events):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for ev in events:
            data = ev if isinstance(ev, str) else json.dumps(ev, ensure_ascii=False)
            self.wfile.write(f'data: {data}\n\n'.encode('utf-8'))
            self.wfile.flush()

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length) or b'{}'
        a = self.headers.get('Authorization', '')
        if self.path == '/video/v1/assets':
            if a != 'Bearer sk-good':
                return self._json(401, {'error': {'message': 'invalid token'}})
            ctype = self.headers.get('Content-Type', '')
            assert ctype.startswith('multipart/form-data; boundary='), ctype
            assert b'name="file"; filename="image.png"' in raw and b'fake-png' in raw, raw[:200]
            state['uploads'] += 1
            return self._json(200, {'id': 'asset1', 'url': 'https://api.nycatai.com/v1/assets/asset1/content'})
        if self.path in ('/image/v1/images/edits', '/image/v1/images/async/edits'):
            if a != 'Bearer sk-good':
                return self._json(401, {'error': {'message': 'invalid token'}})
            ctype = self.headers.get('Content-Type', '')
            assert ctype.startswith('multipart/form-data; boundary='), ctype
            form = {'images': raw.count(b'name="image"; filename="image'), 'size': b'name="size"' in raw,
                    'rf_url': b'name="response_format"\r\n\r\nurl' in raw, 'prompt': '换背景'.encode('utf-8') in raw,
                    'async': 'async' in self.path}
            state['edit_forms'].append(form)
            if form['async']:
                return self._json(200, {'status': 'queued', 'task_id': f'task_edit_{time.time_ns() % 10**9}'})
            return self._json(200, {'created': 1, 'data': [{'b64_json': base64.b64encode(PNG).decode('ascii')}]})
        body = json.loads(raw)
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
        if self.path == '/video/v1/videos':
            state['video_bodies'].append(body)
            prompt = body.get('prompt', '')
            if prompt == 'unconfirmed':
                return self._json(400, {'error': {'message': 'submission state unknown', 'code': 'submission_unconfirmed'}})
            if prompt == 'toolong':
                return self._json(400, {'error': {'message': 'duration must be 4-15 seconds', 'code': 'invalid_request'}})
            kind = {'slow': 'slow', 'fail': 'fail', 'internal': 'internal', 'broken': 'broken', 'gone': 'gone'}.get(prompt, 'ok')
            tid = f'vtask_{kind}_{time.time_ns() % 10**9}'
            return self._json(200, {'id': tid, 'task_id': tid, 'status': 'queued', 'progress': 0})
        if self.path.endswith('/v1/chat/completions'):
            group = self.path.split('/')[1]
            body['_group'] = group
            state['chat_bodies'].append(body)
            assert body.get('stream') is True and body.get('max_completion_tokens'), body
            content = body['messages'][-1]['content']
            if body.get('model') == 'limited':
                return self._json(403, {'error': {'message': 'This token has no access to model limited (request id: x)', 'type': 'new_api_error'}})
            if body.get('model') == 'nope':
                return self._json(503, {'error': {'message': f'No available channel for model nope under group {group} (distributor)', 'code': 'model_not_found'}})
            if content == 'midbreak':
                return self._sse([{'choices': [{'delta': {'content': '前半段'}}]}, {'error': {'message': 'upstream relay reset', 'code': 'bad_response'}}])
            if content == 'empty':
                return self._sse([{'choices': [{'delta': {'reasoning_content': '想了很久'}, 'finish_reason': 'length'}]}, '[DONE]'])
            reply = '收到文件' if '```' in content else '你好，我是测试模型'
            return self._sse([
                {'choices': [{'delta': {'role': 'assistant'}}]},
                {'choices': [{'delta': {'content': reply[:3]}}]},
                {'choices': [{'delta': {'content': reply[3:]}, 'finish_reason': 'stop'}]},
                {'choices': [], 'usage': {'prompt_tokens': 12, 'completion_tokens': 34, 'total_tokens': 46}},
                '[DONE]',
            ])
        if self.path == '/image/v1/images/generations':
            assert body.get('response_format') == 'url', body
            if body.get('model') == 'seedream-5.5-lite':  # 这类型号不管 response_format，只回 base64
                return self._json(200, {'created': 1, 'data': [{'b64_json': base64.b64encode(PNG).decode('ascii')}]})
            return self._json(200, {'created': 1, 'data': [{'url': f'http://127.0.0.1:{PORT}/img/sync{i}.png'} for i in range(body.get('n', 1))]})
        return self._json(404, {'error': {'message': 'not found'}})

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

home = tempfile.mkdtemp(prefix='nycatai-home-')
work = tempfile.mkdtemp(prefix='nycatai-work-')
pathlib.Path(work, 'face.png').write_bytes(PNG)
pathlib.Path(work, 'notimg.png').write_bytes(b'hello, not an image')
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
run('signup', ['signup'], expect=0, must=['/auth/login?redirect=/api-keys', '/redeem', 'login'])
run('login 错误密钥不保存', ['login'], stdin=b'sk-wrong\n', expect=1, must=['无效'])
assert not os.path.exists(os.path.join(home, '.nycatai', 'config.json'))
run('login 管道输入', ['login'], stdin=b'sk-good\n', expect=0, must=['已保存'])
cfg = json.load(open(os.path.join(home, '.nycatai', 'config.json'), encoding='utf-8'))
assert cfg['api_key'] == 'sk-good'
run('check 读文件', ['check'], expect=0, must=['密钥可用', '¥3.80', '到期时间'])
run('image 异步成功', ['image', '橘猫程序员'], expect=0, must=['已提交', '已保存', '.webp', '约 2 小时后失效'])
run('image 两张', ['image', '两只猫', '--n', '2'], expect=0, must=['已保存'])
run('image 同步', ['image', '同步猫', '--sync', '--n', '2'], expect=0, must=['已保存', 'sync1.png'])
out = run('image 同步 b64_json 也能保存', ['image', '海边', '--sync', '--model', 'seedream-5.5-lite', '--out', 'b64'], expect=0,
    must=['已保存'], must_not=['没有图片', '约 2 小时后失效'])
assert any(f.suffix == '.png' and f.read_bytes() == PNG for f in pathlib.Path(work, 'b64').iterdir())
run('图生图 同步两张参考图', ['image', '换背景', '--sync', '--image', 'face.png', '--image', 'face.png'], expect=0,
    must=['图生图', '跟随参考图', '已保存'])
ef = state['edit_forms'][-1]
assert ef == {'images': 2, 'size': False, 'rf_url': True, 'prompt': True, 'async': False}, ef
run('图生图 异步带尺寸', ['image', '换背景', '--image', 'face.png', '--size', '1536x1024'], expect=0, must=['已提交', '已保存'])
ef = state['edit_forms'][-1]
assert ef['async'] and ef['size'] and ef['images'] == 1, ef
run('图生图 参考图不收 http', ['image', 'x', '--image', 'http://example.com/a.png'], expect=1, must=['https'])
run('图生图 参考图不是图片', ['image', 'x', '--image', 'notimg.png'], expect=1, must=['不是 png'])
run('图生图 参考图找不到', ['image', 'x', '--image', 'nofile.png'], expect=1, must=['找不到'])
run('image 慢任务退出码 3', ['image', 'slow', '--wait', '3'], expect=3, must=['result task_slow', '不要重新提交'])
run('image 失败不透传原文', ['image', 'fail'], expect=1, must=['费用自动退还', '内容未通过审核'], must_not=['channel', 'upstream'])
run('image 参数错放行文档提示', ['image', 'bad'], expect=1, must=['该型号不支持 21:9'])
run('image 无可用资源不透传', ['image', 'internal'], expect=1, must=['该型号暂时不可用'], must_not=['channel', 'upstream', 'relay'])
run('环境变量优先 + 额度不足', ['image', 'x'], key='sk-poor', expect=1, must=['额度不足', '/redeem'])
run('张数越界', ['image', 'x', '--n', '5'], expect=1, must=['1 到 4'])
run('不跟随跳转', ['check'], key='sk-redirect', expect=1, must=['HTTP 302'])
assert state['evil'] == 0, '跟随了跳转'
assert state['auth_seen_on_img'] == 0, '下载图片带了密钥'
run('debug 输出到 stderr', ['--debug', 'image', 'internal'], expect=1)
run('connect 已有可用密钥', ['connect', '--no-browser', '--no-window'], expect=0, must=['已经配置好'])
run('connect 环境变量密钥无效', ['connect', '--no-browser', '--no-window'], key='sk-bad', expect=1, must=['NYCATAI_API_KEY', '删掉'])
run('check 无效密钥退出码 2', ['check'], key='sk-bad', expect=2, must=['connect'])
run('logout', ['logout'], expect=0, must=['已删除'])
run('logout 后 check', ['check'], expect=2, must=['connect'])
run('connect 等不到粘贴退出码 3', ['connect', '--no-browser', '--no-window', '--wait', '3'], expect=3, must=['login', '还没等到'])

# connect 在等的时候，用户在另一个终端里 login 保存了密钥
_env = dict(base_env)
_bg = subprocess.Popen([sys.executable, '-I', SCRIPT, 'connect', '--no-browser', '--no-window', '--wait', '30'],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_env, cwd=work)
time.sleep(3)
run('  另一个终端 login', ['login'], stdin=b'sk-good\n', expect=0, must=['已保存'])
_out, _err = _bg.communicate(timeout=40)
_ok = _bg.returncode == 0 and '密钥已保存' in _out.decode('utf-8') and 'sk-good' not in _out.decode('utf-8')
results.append(_ok)
print(f"{'PASS' if _ok else 'FAIL'} connect 等到粘贴后退出码 0: rc={_bg.returncode}")
if not _ok:
    print('  stdout:', _out.decode('utf-8'), _err.decode('utf-8'))

run('login --window 第一次粘错再粘对', ['login', '--window'], stdin=b'sk-wrong\nsk-good\n', expect=0,
    must=['收到 8 个字符', '无效', '已保存', '可以关闭这个窗口'])
run('login --window 三次都空', ['login', '--window'], stdin=b'\n\n\n', expect=1, must=['重新粘贴'])
run('logout 收尾', ['logout'], expect=0)

# ---- 0.3.0：价目、视频、对话 ----
run('models 不需要密钥', ['models'], expect=0, must=['codex', '[对话/生图]', 'video', '[视频]', '价格最低'],
    must_not=['qa', 'QA', 'baseurl', '换算为', 'default'])
run('models --group video', ['models', '--group', 'video'], expect=0,
    must=['minimax-h3-768p-lite  ¥0.065/秒（默认）', 'seedance-2.0-tj1  ¥1.10/条', 'sd-2.0-720p-pro  按 token 计费'])
run('models --group codex', ['models', '--group', 'codex'], expect=0,
    must=['gpt-5.6-sol  每百万 token 输入 ¥0.65 / 输出 ¥3.90（默认）', 'gpt-image-2.6-flare-1k  ¥0.0039/张（默认）',
          'az-gpt-image-2  ¥0.0195/张起'])
run('models 不展示内部分组', ['models', '--group', 'qa'], expect=1, must=['没有'])
run('models 分组写错', ['models', '--group', '../x'], expect=1, must=['写错'])
run('video 估价不需要密钥', ['video', '一只猫', '--dry-run'], expect=0, must=['¥0.065/秒 × 5 秒', '没有提交'])
run('video 估价按条', ['video', '一只猫', '--model', 'seedance-2.0-tj1', '--dry-run'], expect=0, must=['约 ¥1.10/条'])
run('video 型号不在价目', ['video', '一只猫', '--model', 'no-such', '--dry-run'], expect=1, must=['models --group video'])
run('video 没有密钥', ['video', '一只猫'], expect=2, must=['connect'])
run('login 供视频对话用', ['login'], stdin=b'sk-good\n', expect=0, must=['已保存'])
run('video 成功', ['video', '橘猫在雨里散步'], expect=0, must=['已提交', '预计扣费 约 ¥0.3', '已保存', '.mp4', '24 小时'])
vb = state['video_bodies'][-1]
assert vb == {'model': 'minimax-h3-768p-lite', 'prompt': '橘猫在雨里散步', 'duration': 5, 'aspect_ratio': '16:9'}, vb
run('video 其他家用 ratio + 参考图上传 + extra', ['video', '参考图里的人挥手', '--model', 'sd-2.0-720p', '--seconds', '8',
    '--ratio', '9:16', '--image', 'face.png', '--image', 'https://example.com/b.webp', '--extra', '{"lock_face": false}'], expect=0, must=['已保存'])
vb = state['video_bodies'][-1]
assert vb['ratio'] == '9:16' and 'aspect_ratio' not in vb and vb['duration'] == 8 and vb['lock_face'] is False, vb
assert vb['reference_image_urls'] == ['https://api.nycatai.com/v1/assets/asset1/content', 'https://example.com/b.webp'], vb
assert state['uploads'] == 1
run('video 首帧', ['video', '动起来', '--first-frame', 'face.png'], expect=0, must=['已保存'])
assert state['video_bodies'][-1]['first_frame_url'].startswith('https://api.nycatai.com/v1/assets/')
assert state['video_bodies'][-1]['lock_face'] is False  # 目录里 minimax 不支持锁脸
run('video wan 带图自动关锁脸', ['video', '人物挥手', '--model', 'wan-3.0-720p', '--image', 'face.png'], expect=0,
    must=['自动加上 lock_face: false', '已保存'])
assert state['video_bodies'][-1]['lock_face'] is False
hits = state['catalog_hits']
run('video wan 显式 lock_face 不改', ['video', '人物挥手', '--model', 'wan-3.0-720p', '--image', 'face.png', '--extra', '{"lock_face": true}'],
    expect=0, must_not=['自动加上'])
assert state['video_bodies'][-1]['lock_face'] is True and state['catalog_hits'] == hits
run('video 目录标不支持锁脸的也补', ['video', '人物挥手', '--model', 'sd-2.0-720p-pro', '--image', 'face.png'], expect=0,
    must=['自动加上 lock_face: false'])
assert state['video_bodies'][-1]['lock_face'] is False
run('video 支持锁脸的型号带图不加', ['video', '人物挥手', '--model', 'sd-2.0-720p', '--image', 'face.png'], expect=0, must_not=['自动加上'])
assert 'lock_face' not in state['video_bodies'][-1]
run('video 不带图不加', ['video', '风景', '--model', 'wan-3.0-720p'], expect=0, must_not=['自动加上'])
assert 'lock_face' not in state['video_bodies'][-1]
run('video 参考图不收 http', ['video', 'x', '--image', 'http://example.com/a.png'], expect=1, must=['https'])
run('video 参考图找不到', ['video', 'x', '--image', 'nofile.png'], expect=1, must=['找不到'])
run('video extra 不是对象', ['video', 'x', '--extra', '[1]'], expect=1, must=['JSON 对象'])
run('video 时长越界', ['video', 'x', '--seconds', '99'], expect=1, must=['1 到 30'])
run('video 参数错放行文档提示', ['video', 'toolong'], expect=1, must=['duration must be 4-15'])
run('video 提交未确认不让重提', ['video', 'unconfirmed'], expect=1, must=['不要重新提交', '/media'])
run('video 慢任务退出码 3', ['video', 'slow', '--wait', '3'], expect=3, must=['video-result vtask_slow', '不要重新提交'])
run('video 审核失败放行', ['video', 'fail'], expect=1, must=['费用自动退还', '内容未通过审核', '原样重试'])
run('video 内部失败不透传', ['video', 'internal'], expect=1, must=['费用自动退还'], must_not=['upstream', 'channel', 'relay'])
run('video 下载失败给重试办法', ['video', 'broken'], expect=1, must=['下载失败', 'video-result vtask_broken'])
run('video-result 已完成', ['video-result', 'vtask_ok_1'], expect=0, must=['已保存'])
run('video-result 任务不存在', ['video-result', 'vtask_gone_1'], expect=1, must=['不存在'])
assert state['auth_seen_on_img'] == 0, '取价目或下载带了密钥'
run('额度不足提示兑换码', ['video', 'x'], key='sk-poor', expect=1, must=['兑换活动兑换码'])

run('chat 默认分组', ['chat', '你好'], expect=0, must=['【纽猫 codex 分组 · gpt-5.6-sol 的回答】', '你好，我是测试模型', '输入 12 tokens，输出 34 tokens'])
cb = state['chat_bodies'][-1]
assert cb['_group'] == 'codex' and cb['model'] == 'gpt-5.6-sol' and cb['max_completion_tokens'] == 16000, cb
assert cb['stream_options'] == {'include_usage': True} and 'reasoning_effort' not in cb, cb
pathlib.Path(work, 'demo.py').write_text('print(1)\n', encoding='utf-8')
pathlib.Path(work, '.env').write_text('SECRET=1\n', encoding='utf-8')
run('chat 带文件 + 指定分组型号', ['chat', '看看这段代码', '--group', 'claude', '--model', 'claude-sonnet-5-5', '--file', 'demo.py',
    '--system', '简短回答', '--effort', 'high', '--max-tokens', '4000'], expect=0, must=['收到文件', 'claude-sonnet-5-5'])
cb = state['chat_bodies'][-1]
assert cb['_group'] == 'claude' and cb['messages'][0] == {'role': 'system', 'content': '简短回答'}, cb
assert 'print(1)' in cb['messages'][-1]['content'] and cb['reasoning_effort'] == 'high' and cb['max_completion_tokens'] == 4000, cb
n_before = len(state['chat_bodies'])
run('chat 不发 .env', ['chat', 'x', '--file', '.env'], expect=1, must=['不会发送'])
run('chat 不发保存密钥的目录', ['chat', 'x', '--file', os.path.join(home, '.nycatai', 'config.json')], expect=1, must=['不会发送'])
assert len(state['chat_bodies']) == n_before, '敏感文件被发出去了'
run('chat 从标准输入读', ['chat', '-'], stdin='从管道来的问题'.encode('utf-8'), expect=0, must=['你好'])
assert state['chat_bodies'][-1]['messages'][-1]['content'] == '从管道来的问题'
run('chat 分组没有默认型号', ['chat', 'x', '--group', 'claude'], expect=1, must=['models --group claude'])
run('chat 分组名不对', ['chat', 'x', '--group', 'Bad/Group'], expect=1, must=['models'])
run('chat 型号不可用', ['chat', 'x', '--model', 'nope'], expect=1, must=['暂时不可用', 'models --group codex'], must_not=['distributor', 'channel'])
run('chat 密钥限制了型号', ['chat', 'x', '--model', 'limited'], expect=1, must=['限制了可用型号', 'logout 后再 connect'], must_not=['request id'])
run('chat 中途断开', ['chat', 'midbreak'], expect=1, must=['前半段', '中途断开'], must_not=['upstream', 'relay'])
run('chat 没有正文', ['chat', 'empty'], expect=1, must=['--max-tokens'], must_not=['想了很久'])
run('chat 额度不足', ['chat', 'x'], key='sk-poor', expect=1, must=['额度不足'])
run('chat 长度上限越界', ['chat', 'x', '--max-tokens', '10'], expect=1, must=['256'])
run('logout 收尾 2', ['logout'], expect=0)

base_env['NYCATAI_BASE_URL'] = 'http://example.com'
run('拒绝非 https 地址', ['check'], key='sk-good', expect=1)

saved = [f for f in os.listdir(os.path.join(work, 'nycatai-images'))]
print('保存的文件：', sorted(saved))
print('保存的视频：', sorted(os.listdir(os.path.join(work, 'nycatai-videos'))))
print('全部通过' if all(results) else f'有失败：{results.count(False)} 项')
srv.shutdown()
