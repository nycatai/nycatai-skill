#!/usr/bin/env python3
"""纽猫 NYCATAI 脚本（Skill 简易测试版，只用 Python 标准库，需要 3.8+）：生图、生视频、调用对话模型。

用法：
    nycatai.py connect                     一步接入：打开纽猫登录页，弹出终端窗口让用户粘贴密钥，等到保存为止
    nycatai.py signup                      打印注册、充值、复制密钥的步骤（弹不出窗口时用）
    nycatai.py login                       在自己的终端里运行：隐藏输入密钥，校验后保存
    nycatai.py logout                      删除保存的密钥
    nycatai.py check                       检查密钥能不能用、还剩多少额度
    nycatai.py models [--group 分组]        查看分组、型号和挂牌价（公开价目，不需要密钥）
    nycatai.py image "提示词" [选项]        生图并保存到本地（--image 参考图 = 图生图）
    nycatai.py result <任务号> [...]        继续等还没出图的任务
    nycatai.py video "提示词" [选项]        生视频并保存到本地（--dry-run 只估价不提交）
    nycatai.py video-result <任务号> [...]  继续等还没出片的视频任务
    nycatai.py chat "问题" [选项]           把问题交给指定分组的对话模型，打印回答

密钥读取顺序：环境变量 NYCATAI_API_KEY → ~/.nycatai/config.json。脚本不打印密钥。

退出码：0 成功；1 出错；2 没有密钥；3 还在等（图或视频还没生成完，或 connect 还没等到用户粘贴）。
"""

import argparse
import base64
import getpass
import http.client
import json
import locale
import os
import pathlib
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

VERSION = '0.4.0'
DEFAULT_BASE = 'https://api.nycatai.com'
PORTAL = 'https://nycatai.com'
DEFAULT_MODEL = 'gpt-image-2.6-flare-1k'
DEFAULT_SIZE = '1024x1024'
DEFAULT_WAIT = 110  # 秒：留在常见 agent 命令超时（2 分钟）以内，没出图就退出码 3
POLL_INTERVAL = 5
CONFIG_DIR = pathlib.Path.home() / '.nycatai'
CONFIG_FILE = CONFIG_DIR / 'config.json'
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}
UNLIMITED_HARD_LIMIT = 100000000

# 视频：默认挑最便宜的按秒型号，体验额度也够试几条；用户指定型号时用 --model
DEFAULT_VIDEO_MODEL = 'minimax-h3-768p-lite'
DEFAULT_VIDEO_SECONDS = 5
DEFAULT_VIDEO_RATIO = '16:9'
VIDEO_POLL_INTERVAL = 15  # 文档建议轮询间隔不低于 15 秒
ASSET_LIMIT = 20 * 1024 * 1024  # 参考图上传上限 20 MB
# 带参考图 / 首帧时网关要求显式关锁脸的型号前缀（不传会 400）；另外以视频目录 caps.lock_face.allowed 为 false 的型号补充
NO_LOCK_FACE_PREFIXES = ('wan-3.0-', 'kling-4.0-', 'seedance-2.0-tj')

# 对话：默认分组和各分组的默认型号（与门户一键接入一致）；其他分组要用 --model 指定
DEFAULT_CHAT_GROUP = 'codex'
GROUP_DEFAULT_CHAT_MODELS = {
    'codex': 'gpt-5.6-sol',
    'codex_pro': 'gpt-5.6-sol',
    'codex_max': 'gpt-5.6-sol',
    'claude_anti': 'claude-opus-5-5',
    'gemini_ultra': 'gemini-4-argon',
    'gemini_vt': 'gemini-4-argon',
}
DEFAULT_MAX_TOKENS = 16000  # 含推理用量；太小会被推理吃光、没有正文
CHAT_FILE_LIMIT = 200 * 1024
CHAT_TOTAL_LIMIT = 500 * 1024
GROUP_RE = re.compile(r'^[a-z][a-z0-9_]{0,39}$')
# models 列表里不展示的分组：内部用、没有说明的会员身份组
HIDDEN_GROUPS = {'default', 'qa', 'test'}

EXIT_OK, EXIT_ERR, EXIT_NO_KEY, EXIT_PENDING = 0, 1, 2, 3

# 接口报错原文默认不透传，只放行文档里写明的参数类提示；其余按状态码换成固定说法
SAFE_PREFIXES = (
    '该型号不支持', 'n must be between',
    # 视频文档「错误处理」表里公开的提示
    'duration must be', 'ratio must be one of', 'unsupported reference file type',
    'reference audio/video requires', 'lock_face=true requires', 'invalid_materials',
    'unsupported_material_mode', 'unsupported_audio_control',
    '内容未通过审核', '参考素材无法下载', '该档位不接受含真人', '该档位当前不可用',
)

DEBUG = False


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code or ''
        self.message = message or ''


class NetError(Exception):
    pass


class UsageError(Exception):
    """参数或本地文件不对，消息可以直接给用户看。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # 带密钥的请求不跟随跳转，免得把 Authorization 头带到别的地址
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_api_opener = urllib.request.build_opener(_NoRedirect)


def setup_output():
    # agent 多按 UTF-8 读命令输出；用户自己设了 PYTHONIOENCODING 就照用户的
    if os.environ.get('PYTHONIOENCODING'):
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


def say(text=''):
    print(text, flush=True)


def debug(text):
    if DEBUG:
        print('[debug] ' + text, file=sys.stderr, flush=True)


def base_url():
    url = os.environ.get('NYCATAI_BASE_URL', DEFAULT_BASE).strip().rstrip('/')
    parsed = urllib.parse.urlparse(url)
    local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and local):
        raise SystemExit('NYCATAI_BASE_URL 必须是 https 地址')
    return url


def load_key():
    key = os.environ.get('NYCATAI_API_KEY', '').strip()
    if key:
        return key, 'env'
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return '', ''
    except (OSError, ValueError):
        say('保存的密钥文件读不了，请运行 connect 重新接入。')
        return '', ''
    key = str(data.get('api_key', '')).strip() if isinstance(data, dict) else ''
    return (key, 'file') if key else ('', '')


def save_key(key):
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix('.tmp')
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'api_key': key, 'saved_at': int(time.time())}, f)
    os.replace(str(tmp), str(CONFIG_FILE))
    try:
        os.chmod(str(CONFIG_FILE), 0o600)
    except OSError:
        pass


def parse_error(raw):
    try:
        data = json.loads(raw.decode('utf-8', errors='replace'))
    except ValueError:
        return '', ''
    if not isinstance(data, dict):
        return '', ''
    err = data.get('error')
    if isinstance(err, dict):
        return str(err.get('code') or err.get('type') or ''), str(err.get('message') or '')
    if isinstance(err, str):
        return '', err
    return str(data.get('code') or ''), str(data.get('message') or '')


def api(method, path, key, body=None, timeout=60, raw=None, content_type=None):
    url = base_url() + path
    headers = {'User-Agent': 'nycatai-skill/' + VERSION, 'Accept': 'application/json'}
    data = None
    if raw is not None:
        data = raw
        headers['Content-Type'] = content_type
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    if key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _api_opener.open(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        raw = e.read() or b''
        code, message = parse_error(raw)
        debug(f'{method} {path} -> HTTP {e.code} code={code!r} message={message[:300]!r}')
        raise ApiError(e.code, code, message)
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
        reason = getattr(e, 'reason', e)
        debug(f'{method} {path} -> 网络错误 {reason!r}')
        raise NetError(str(reason))
    debug(f'{method} {path} -> HTTP {status}')
    try:
        return json.loads(raw.decode('utf-8'))
    except ValueError:
        raise ApiError(status, 'bad_response', '')


def safe_text(text):
    text = (text or '').strip()
    return text[:200] if text.startswith(SAFE_PREFIXES) else ''


GIFT_URL = f'{PORTAL}/redeem#activity'


def friendly(err):
    if isinstance(err, NetError):
        return '连不上纽猫服务，请检查网络后再试。'
    s, code, msg = err.status, err.code.lower(), err.message
    both = code + ' ' + msg.lower()
    if s == 401:
        return f'密钥无效、已停用或已过期。到 {PORTAL}/api-keys 检查，或运行 connect 换一把。'
    if 'quota' in both or '额度' in msg or '余额' in msg:
        return (f'额度不足：账户余额或这把密钥的额度不够。新用户可以先到 {GIFT_URL} 领新人免费额度；'
                f'也可以到 {PORTAL}/redeem 兑换活动兑换码或充值，或到 {PORTAL}/api-keys 调高这把密钥的额度。')
    if s == 429:
        return '请求太频繁，稍等一会儿再试。'
    if 'model_not_found' in both or 'no available' in both or '不可用' in msg:
        return '该型号暂时不可用，换个型号或稍后再试。'
    if s == 403 and 'no access to model' in msg.lower():
        return (f'这把密钥限制了可用型号，不包含这次要用的型号。到 {PORTAL}/api-keys 编辑这把密钥放开型号，'
                '或换一把不限型号的密钥（logout 后再 connect）。')
    if s == 403:
        return (f'没有权限调用：这把密钥可能限制了型号或 IP。到 {PORTAL}/api-keys 检查密钥设置。'
                        + (f'（{safe_text(msg)}）' if safe_text(msg) else ''))
    if s in (400, 404, 422):
        detail = safe_text(msg)
        return '请求参数有误' + (f'：{detail}' if detail else '，请检查提示词和尺寸。')
    if s >= 500:
        return '服务暂时繁忙，请稍后再试。'
    return f'请求失败（HTTP {s}）。'


def require_key():
    key, _ = load_key()
    if not key:
        say('还没有配置纽猫密钥。运行 connect 一步接入：它会打开纽猫登录页，')
        say('并弹出一个终端窗口让用户粘贴密钥。请不要把密钥发到对话里。')
        sys.exit(EXIT_NO_KEY)
    return key


# 登录后直接到「API 密钥」页；没有账户的在登录页点注册
KEYS_URL = f'{PORTAL}/auth/login?redirect=/api-keys'


def script_path():
    return str(pathlib.Path(__file__).resolve())


def login_hint():
    return f'python "{script_path()}" login'


def env_removal_hint():
    if os.name == 'nt':
        return "[Environment]::SetEnvironmentVariable('NYCATAI_API_KEY', $null, 'User')（在 PowerShell 里运行，然后重开 AI 客户端）"
    return '从 ~/.bashrc、~/.zshrc 等启动文件里删掉 NYCATAI_API_KEY 那一行，然后重开终端和 AI 客户端'


def verify_key(key):
    """'ok'：可用；'invalid'：无效或已停用；'unknown'：暂时校验不了。"""
    try:
        api('GET', '/v1/dashboard/billing/subscription', key)
        return 'ok'
    except ApiError as e:
        return 'invalid' if e.status == 401 else 'unknown'
    except NetError:
        return 'unknown'


def config_stamp():
    try:
        st = CONFIG_FILE.stat()
        return (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return None


def open_login_window():
    """在新的终端窗口里运行 login --window。成功打开返回 True。"""
    cmd = [sys.executable, script_path(), 'login', '--window']
    try:
        if os.name == 'nt':
            subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
            return True
        if sys.platform == 'darwin':
            # 用 .command 文件交给“终端”打开，不需要自动化授权
            CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            launcher = CONFIG_DIR / 'login.command'
            launcher.write_text('#!/bin/sh\nexec ' + ' '.join(shlex.quote(c) for c in cmd) + '\n', encoding='utf-8')
            os.chmod(str(launcher), 0o700)
            return subprocess.call(['open', '-a', 'Terminal', str(launcher)]) == 0
        if os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'):
            for term, flag in (('x-terminal-emulator', '-e'), ('gnome-terminal', '--'), ('konsole', '-e'),
                               ('xfce4-terminal', '-x'), ('xterm', '-e')):
                if shutil.which(term):
                    subprocess.Popen([term, flag] + cmd, start_new_session=True)
                    return True
    except OSError as e:
        debug(f'打开终端窗口失败 {e!r}')
    return False


def read_key(prompt):
    if sys.stdin.isatty():
        return getpass.getpass(prompt)
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line


# ---------- 命令 ----------

def cmd_connect(args):
    key, source = load_key()
    if key:
        status = verify_key(key)
        if status == 'ok':
            say('已经配置好纽猫密钥，可以直接用了。')
            return EXIT_OK
        if status == 'unknown':
            say('现有的密钥暂时校验不了（网络或服务繁忙），稍后运行 check 再确认。')
            return EXIT_ERR
        if source == 'env':
            say('环境变量 NYCATAI_API_KEY 里的密钥无效，而且它会优先于保存的密钥。请让用户先删掉它：')
            say('  ' + env_removal_hint())
            say('删掉后再运行 connect。')
            return EXIT_ERR
        say('已保存的密钥无效或已停用，需要换一把。')

    if not args.no_browser:
        try:
            opened = webbrowser.open(KEYS_URL)
        except Exception:
            opened = False
        say(('已在浏览器打开：' if opened else '请让用户在浏览器打开：') + KEYS_URL)
    say('请用户：')
    say('  1. 登录纽猫（没有账户就点注册；新注册的账户会自动带一把密钥），登录后会到「API 密钥」页；')
    say('     页面上没有密钥的话，点“新建”建一把；')
    say('  2. 点密钥右边的复制按钮；')

    before = config_stamp()
    window = False if args.no_window else open_login_window()
    if window:
        say('  3. 在刚弹出的终端窗口里粘贴，按回车。输入的内容不会显示。')
    else:
        say('  3. 在自己的终端里运行下面这条命令，粘贴后按回车（输入的内容不会显示）：')
        say('     ' + login_hint())
    say('不要把密钥发到对话里。生图、视频、对话都从账户余额扣费；新用户可以先到 '
        f'{GIFT_URL} 领新人免费额度，之后余额不足时到 {PORTAL}/redeem 兑换或充值。')

    deadline = time.time() + max(args.wait, 0)
    while time.time() < deadline:
        time.sleep(2)
        if config_stamp() != before:
            say('密钥已保存，可以用了。')
            return EXIT_OK
    say('还没等到用户粘贴密钥。用户说好了以后，运行 check 确认。')
    return EXIT_PENDING


def cmd_signup(_args):
    say('接入纽猫 NYCATAI，需要用户本人完成以下几步：')
    say()
    say(f'1. 打开 {KEYS_URL} 登录纽猫。没有账户就点注册（填用户名和邮箱，收邮箱验证码，通过人机验证），')
    say('   新注册的账户会自动带一把密钥。登录后到「API 密钥」页；没有密钥就点“新建”建一把。')
    say('2. 点密钥右边的复制按钮。')
    say('3. 在自己的终端里运行下面这条命令，粘贴后按回车（输入的内容不会显示）：')
    say(f'   {login_hint()}')
    say('   也可以改为设置环境变量 NYCATAI_API_KEY。')
    say(f'4. 新用户到 {GIFT_URL} 「新人福利」领免费体验额度，可以直接用来生图、生视频。')
    say(f'5. 生图、视频、对话都从账户余额扣费，价格见 {PORTAL}/models ；余额不足时到 {PORTAL}/redeem 「兑换与购买」兑换或充值。')
    say()
    say('请不要把密钥贴到对话里。完成后告诉我“好了”，我会先检查密钥再继续。')
    return EXIT_OK


def cmd_login(args):
    window = getattr(args, 'window', False)
    if window:
        say('纽猫 NYCATAI：保存密钥')
        say()
        say('1. 在浏览器里登录纽猫，到「API 密钥」页，点密钥右边的复制按钮。')
        say('2. 回到这个窗口粘贴（Ctrl+V 或鼠标右键），按回车。输入的内容不会显示。')
        say()
    if os.environ.get('NYCATAI_API_KEY', '').strip():
        say('提示：当前已设置环境变量 NYCATAI_API_KEY，脚本会优先用它，而不是这里保存的密钥。')
    rc = EXIT_ERR
    for _ in range(3 if window else 1):
        try:
            key = read_key('粘贴纽猫密钥后按回车：').strip()
        except EOFError:
            say('没有收到密钥，未保存。')
            break
        if not key:
            say('没有收到内容，请重新粘贴。' if window else '没有收到密钥，未保存。')
            continue
        say(f'收到 {len(key)} 个字符，正在校验……')
        if any(c.isspace() for c in key):
            say('密钥里不该有空格或换行，请重新复制后再粘贴。')
            continue
        status = verify_key(key)
        if status == 'invalid':
            say('这把密钥无效或已停用，未保存。请回到「API 密钥」页重新复制。')
            continue
        if status == 'unknown':
            say('密钥暂时校验不了（网络或服务繁忙），先保存，稍后运行 check 再确认。')
        save_key(key)
        say(f'已保存到 {CONFIG_FILE}（只有你的用户能读）。')
        if window:
            say('可以关闭这个窗口，回到 AI 对话里继续。')
        rc = EXIT_OK
        break
    if window:
        try:
            input('按回车关闭窗口……')
        except EOFError:
            pass
    return rc


def cmd_logout(_args):
    try:
        CONFIG_FILE.unlink()
        say('已删除保存的密钥。')
    except FileNotFoundError:
        say('没有保存的密钥。')
    if os.environ.get('NYCATAI_API_KEY', '').strip():
        say('注意：环境变量 NYCATAI_API_KEY 仍然设着，需要的话请自己删掉。')
    return EXIT_OK


def cmd_check(_args):
    key = require_key()
    try:
        sub = api('GET', '/v1/dashboard/billing/subscription', key)
        usage = api('GET', '/v1/dashboard/billing/usage', key)
    except (ApiError, NetError) as e:
        say('密钥检查没通过：' + friendly(e))
        return EXIT_NO_KEY if isinstance(e, ApiError) and e.status == 401 else EXIT_ERR
    hard = float(sub.get('hard_limit_usd') or 0)
    used = float(usage.get('total_usage') or 0) / 100
    until = int(sub.get('access_until') or 0)
    say('密钥可用。')
    if hard >= UNLIMITED_HARD_LIMIT:
        say(f'这把密钥不限额，实际可用以账户余额为准（{PORTAL}/dashboard 查看）。')
    else:
        say(f'这把密钥剩余约 ¥{max(hard - used, 0):.2f}（已用 ¥{used:.2f}）。账户余额见 {PORTAL}/dashboard 。')
    if until > 0:
        say('密钥到期时间：' + time.strftime('%Y-%m-%d %H:%M', time.localtime(until)))
    return EXIT_OK


def unique_path(folder, stem, ext):
    path = folder / (stem + ext)
    i = 2
    while path.exists():
        path = folder / f'{stem}-{i}{ext}'
        i += 1
    return path


def download(url, folder, stem):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('https', 'http'):
        return None
    ext = pathlib.PurePosixPath(parsed.path).suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = '.png'
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem, ext)
    req = urllib.request.Request(url, headers={'User-Agent': 'nycatai-skill/' + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
        debug(f'下载失败 {e!r}')
        return None
    path.write_bytes(data)
    return path


def sniff_ext(data):
    """按文件头认图片格式，认不出返回 None。"""
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return '.webp'
    if data.startswith(b'GIF8'):
        return '.gif'
    return None


def save_b64(b64, folder, stem):
    """保存 b64_json 返回的图片，成功返回本地路径。"""
    if b64.startswith('data:'):
        b64 = b64.split(',', 1)[-1]
    try:
        data = base64.b64decode(b64)
    except ValueError:
        return None
    if not data:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem, sniff_ext(data) or '.png')
    path.write_bytes(data)
    return path


def image_items(data):
    """从返回的 data 数组取图片：有 url 用 url，没有就用 b64_json（有的型号默认只回 base64）。"""
    items = []
    for x in data if isinstance(data, list) else []:
        if not isinstance(x, dict):
            continue
        if x.get('url'):
            items.append(('url', str(x['url'])))
        elif x.get('b64_json'):
            items.append(('b64', str(x['b64_json'])))
    return items


def report_images(items, out_dir, tag):
    folder = pathlib.Path(out_dir).expanduser()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    for i, (kind, value) in enumerate(items, 1):
        stem = f'nycatai-{stamp}' + (f'-{tag}' if tag else '') + (f'-{i}' if len(items) > 1 else '')
        if kind == 'b64':
            path = save_b64(value, folder, stem)
            say(f'已保存：{path.resolve()}' if path else '返回的图片数据解不开，没能保存。')
            continue
        path = download(value, folder, stem)
        if path:
            say(f'已保存：{path.resolve()}')
        else:
            say('图片下载失败，可以用浏览器打开下面的链接保存。')
        say(f'图片链接（约 2 小时后失效）：{value}')


def load_image_input(item, index):
    """图生图的参考图：本地 png / jpg / webp 或 https 链接（脚本先下载）。返回 (文件名, MIME, 内容)。"""
    item = item.strip()
    if item.startswith('http://'):
        raise UsageError('参考图链接要用 https 地址，或者给本地文件路径。')
    if item.startswith('https://'):
        req = urllib.request.Request(item, headers={'User-Agent': 'nycatai-skill/' + VERSION})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read(ASSET_LIMIT + 1)
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            debug(f'下载参考图失败 {e!r}')
            raise UsageError(f'参考图下载失败：{item}')
        label = item
    else:
        path = pathlib.Path(item).expanduser()
        if not path.is_file():
            raise UsageError(f'找不到图片文件：{item}')
        try:
            if path.stat().st_size > ASSET_LIMIT:
                raise UsageError(f'{path.name} 超过 20 MB。')
            data = path.read_bytes()
        except OSError:
            raise UsageError(f'读不了文件：{path}')
        label = path.name
    if len(data) > ASSET_LIMIT:
        raise UsageError(f'{label} 超过 20 MB。')
    ext = sniff_ext(data)
    if ext not in ('.png', '.jpg', '.webp'):
        raise UsageError(f'{label} 不是 png / jpg / webp 图片。')
    return f'image{index}{ext}', UPLOAD_TYPES[ext], data


def multipart(fields, files):
    """fields: [(名, 值)]；files: [(字段名, (文件名, MIME, 内容))]。返回 (请求体, Content-Type)。"""
    boundary = 'nycatai' + uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode('ascii')
                     + str(value).encode('utf-8') + b'\r\n')
    for name, (filename, mime, data) in files:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f'Content-Type: {mime}\r\n\r\n'.encode('ascii') + data + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode('ascii'))
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


def submit_async(key, body, form=None):
    if form:
        r = api('POST', '/image/v1/images/async/edits', key, raw=form[0], content_type=form[1], timeout=120)
    else:
        r = api('POST', '/image/v1/images/async/generations', key, body, timeout=60)
    tid = None
    if isinstance(r, dict):
        tid = r.get('task_id')
        if not tid and isinstance(r.get('data'), dict):
            tid = r['data'].get('task_id')
    if not tid:
        raise ApiError(200, 'no_task_id', '')
    return str(tid)


def wait_tasks(key, task_ids, out_dir, wait):
    deadline = time.time() + max(wait, 0)
    pending = list(task_ids)
    failed = 0
    net_errors = 0
    while pending:
        for tid in list(pending):
            try:
                r = api('GET', '/image/v1/images/async/result/' + urllib.parse.quote(tid, safe=''), key, timeout=60)
                net_errors = 0
            except NetError:
                net_errors += 1
                if net_errors >= 5:
                    say('连不上纽猫服务，暂停等待。网络恢复后运行：result ' + ' '.join(pending))
                    return EXIT_PENDING
                continue
            except ApiError as e:
                if e.status == 404:
                    say(f'任务 {tid} 不存在或已过期。')
                    pending.remove(tid)
                    failed += 1
                    continue
                say(f'任务 {tid} 查询失败：' + friendly(e))
                return EXIT_ERR
            d = r.get('data') if isinstance(r, dict) else None
            d = d if isinstance(d, dict) else {}
            status = str(d.get('status') or '').lower()
            if status == 'succeeded':
                items = image_items(d.get('data'))
                if items:
                    report_images(items, out_dir, str(task_ids.index(tid) + 1) if len(task_ids) > 1 else '')
                else:
                    say(f'任务 {tid} 显示完成，但没有返回图片。')
                    failed += 1
                pending.remove(tid)
            elif status == 'failed':
                raw = str(d.get('fail_reason') or d.get('error') or d.get('message') or '')
                debug(f'任务 {tid} 失败原文：{raw[:300]!r}')
                moderated = '审核' in raw or 'moderation' in raw.lower() or 'safety' in raw.lower()
                say(f'任务 {tid} 生成失败，费用自动退还。' + ('原因：内容未通过审核。' if moderated else ''))
                say('如果是内容审核没通过，调整提示词；审核偶有误判，原样重试一次通常就能过。')
                pending.remove(tid)
                failed += 1
        if not pending:
            break
        if time.time() + POLL_INTERVAL > deadline:
            say('还在生成，先不等了。不要重新提交（会重复扣费），稍后运行：')
            say('  result ' + ' '.join(pending))
            return EXIT_PENDING
        time.sleep(POLL_INTERVAL)
    return EXIT_ERR if failed == len(task_ids) else EXIT_OK


def cmd_image(args):
    key = require_key()
    prompt = args.prompt.strip()
    if not prompt:
        say('提示词是空的。')
        return EXIT_ERR
    if not 1 <= args.n <= 4:
        say('张数只能是 1 到 4。')
        return EXIT_ERR
    body = {'model': args.model, 'prompt': prompt, 'size': args.size or DEFAULT_SIZE}

    # 图生图：参考图走 multipart 的 /images/edits；没给 --size 时输出比例跟随参考图
    files = []
    if args.image:
        try:
            files = [('image', load_image_input(x, i)) for i, x in enumerate(args.image, 1)]
        except UsageError as e:
            say(str(e))
            return EXIT_ERR
        fields = [('model', args.model), ('prompt', prompt)]
        if args.size:
            fields.append(('size', args.size))
        say(f'图生图：带 {len(files)} 张参考图' + ('。' if args.size else '，没指定 --size，输出比例跟随参考图。'))

    if args.sync:
        say(f'正在生成 {args.n} 张（同步，可能要一两分钟）……')
        try:
            if files:
                raw, ctype = multipart(fields + [('n', args.n), ('response_format', 'url')], files)
                r = api('POST', '/image/v1/images/edits', key, raw=raw, content_type=ctype, timeout=300)
            else:
                body.update({'n': args.n, 'response_format': 'url'})
                r = api('POST', '/image/v1/images/generations', key, body, timeout=300)
        except (ApiError, NetError) as e:
            say('生成失败：' + friendly(e))
            if isinstance(e, NetError):
                say('注意：网络中断时可能已经出图并扣费，先到用量页核对再决定是否重试。')
            return EXIT_ERR
        items = image_items(r.get('data') if isinstance(r, dict) else None)
        if not items:
            say('返回里没有图片。')
            return EXIT_ERR
        report_images(items, args.out, '')
        return EXIT_OK

    # 异步：一个任务出一张，多张就提交多个任务
    body['n'] = 1
    form = multipart(fields + [('n', 1)], files) if files else None
    task_ids = []
    for i in range(args.n):
        try:
            task_ids.append(submit_async(key, body, form))
        except (ApiError, NetError) as e:
            say(f'第 {i + 1} 张提交失败：' + friendly(e))
            if isinstance(e, ApiError) and e.status in (400, 404, 422) and not task_ids:
                say('如果提示该型号不支持异步，可以加 --sync 改用同步再试。')
            break
    if not task_ids:
        return EXIT_ERR
    say('已提交，任务号：' + ' '.join(task_ids))
    return wait_tasks(key, task_ids, args.out, args.wait)


def cmd_result(args):
    key = require_key()
    return wait_tasks(key, args.task_ids, args.out, args.wait)


# ---------- 价目与分组 ----------

KIND_LABELS = {'chat': '对话', 'image': '生图', 'video': '视频'}
KIND_ORDER = {'chat': 0, 'image': 1, 'video': 2}
IMAGE_NAME_HINTS = ('image', 'midjourney', 'mj_', 'nano-banana', 'seedream')


def fetch_pricing():
    """公开价目（与门户模型广场同源），不带密钥。"""
    r = api('GET', '/api/pricing', None, timeout=30)
    if not isinstance(r, dict) or not isinstance(r.get('data'), list):
        raise ApiError(200, 'bad_response', '')
    return r


def model_kind(m):
    if 'openai-video' in (m.get('supported_endpoint_types') or []):
        return 'video'
    name = str(m.get('model_name') or '').lower()
    if any(h in name for h in IMAGE_NAME_HINTS):
        return 'image'
    return 'chat'


def clean_desc(text, limit=60):
    # 分组说明去掉接入地址和“换算为…”的倍率写法，只留一句介绍
    text = re.split(r'\s*(?:baseurl|base_url|https?://)', str(text or ''), flags=re.I)[0]
    text = re.sub(r'^换算为[\d.]+r=1刀[，,；;]?\s*', '', text).strip(' ，,；;。')
    return text[:limit] + ('…' if len(text) > limit else '')


def fmt_money(x):
    # 至少两位小数，最多四位：0.80、1.10、0.065、0.0039
    whole, _, frac = f'{x:.4f}'.rstrip('0').partition('.')
    return f'{whole}.{frac.ljust(2, "0")}'


def price_text(m, group_ratio, kind):
    # 与门户模型广场同口径：实付 = 单价 × 分组倍率；分档计价的型号这里只是最低档
    tier = '起' if m.get('billing_mode') == 'tiered_expr' else ''
    if m.get('quota_type') == 1:
        p = float(m.get('model_price') or 0) * group_ratio
        if m.get('billing_unit') == 'second':
            return f'¥{fmt_money(p)}/秒{tier}'
        return f'¥{fmt_money(p)}/' + {'image': '张', 'video': '条'}.get(kind, '次') + tier
    if kind != 'chat':
        return '按 token 计费'
    # 倍率 1 = 每百万 token 2 元（站内金额单位是人民币）
    inp = float(m.get('model_ratio') or 0) * 2 * group_ratio
    out = inp * float(m.get('completion_ratio') or 1)
    return f'每百万 token 输入 ¥{fmt_money(inp)} / 输出 ¥{fmt_money(out)}{tier}'


def is_default_model(name, group, kind):
    if kind == 'chat':
        return GROUP_DEFAULT_CHAT_MODELS.get(group) == name
    return name == (DEFAULT_MODEL if kind == 'image' else DEFAULT_VIDEO_MODEL)


def cmd_models(args):
    try:
        pr = fetch_pricing()
    except (ApiError, NetError) as e:
        say('取不到价目：' + friendly(e))
        return EXIT_ERR
    ratios = pr.get('group_ratio') or {}
    descs = pr.get('usable_group') or {}
    models = [m for m in pr['data'] if isinstance(m, dict) and m.get('model_name')]

    if args.group:
        g = args.group.strip().lower()
        ms = [m for m in models if g in (m.get('enable_groups') or [])] if GROUP_RE.match(g) else []
        if args.kind:
            ms = [m for m in ms if model_kind(m) == args.kind]
        if not ms or g in HIDDEN_GROUPS:
            say(f'分组 {g} 里没有' + (KIND_LABELS[args.kind] if args.kind else '') + '在售型号，或者分组名写错了。运行 models 查看全部分组。')
            return EXIT_ERR
        ratio = float(ratios.get(g, 1) or 1)
        desc = clean_desc(descs.get(g, ''), 120)
        say(f'分组 {g}' + (f'：{desc}' if desc else ''))
        for kind in ('chat', 'image', 'video'):
            sub = sorted((m for m in ms if model_kind(m) == kind), key=lambda m: m['model_name'])
            if not sub:
                continue
            say(f'  {KIND_LABELS[kind]}：')
            for m in sub:
                mark = '（默认）' if is_default_model(m['model_name'], g, kind) else ''
                say(f'    {m["model_name"]}  {price_text(m, ratio, kind)}{mark}')
        say('以上是挂牌参考价，会员档位可能更低，实际扣费以用量页为准。')
        return EXIT_OK

    groups = {}
    for m in models:
        for g in m.get('enable_groups') or []:
            groups.setdefault(g, set()).add(model_kind(m))
    rows = []
    for g, kinds in groups.items():
        desc = clean_desc(descs.get(g, ''))
        if g in HIDDEN_GROUPS or not desc or (args.kind and args.kind not in kinds):
            continue
        rows.append((min(KIND_ORDER[k] for k in kinds), g, kinds, desc))
    if not rows:
        say('价目里暂时没有可展示的分组。')
        return EXIT_ERR
    say('可用分组（分组名用在 --group 后面）：')
    for _, g, kinds, desc in sorted(rows):
        label = '/'.join(KIND_LABELS[k] for k in sorted(kinds, key=KIND_ORDER.get))
        say(f'  {g}  [{label}]  {desc}')
    say('查某个分组的型号和价格：models --group <分组>。对话用 chat --group <分组>，生图用 image，视频用 video。')
    return EXIT_OK


# ---------- 视频 ----------

UPLOAD_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp'}


def video_estimate(pr, model, seconds):
    """返回预计扣费的说明；价目里没有这个视频型号时返回 None。"""
    m = next((x for x in pr.get('data') or [] if isinstance(x, dict) and x.get('model_name') == model
              and 'video' in (x.get('enable_groups') or [])), None)
    if not m:
        return None
    ratio = float((pr.get('group_ratio') or {}).get('video', 1) or 1)
    if m.get('quota_type') == 1:
        unit = float(m.get('model_price') or 0) * ratio
        if m.get('billing_unit') == 'second':
            return f'约 ¥{unit * seconds:.2f}（¥{fmt_money(unit)}/秒 × {seconds} 秒，带参考视频另计）'
        return f'约 ¥{unit:.2f}/条'
    return f'按 token 计费，见 {PORTAL}/docs/video'


def upload_asset(key, path):
    ext = path.suffix.lower()
    if ext not in UPLOAD_TYPES:
        raise UsageError(f'{path.name} 不是 png / jpg / webp 图片。')
    try:
        data = path.read_bytes()
    except OSError:
        raise UsageError(f'读不了文件：{path}')
    if len(data) > ASSET_LIMIT:
        raise UsageError(f'{path.name} 超过 20 MB。')
    boundary = 'nycatai' + uuid.uuid4().hex
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="image{ext}"\r\n'
            f'Content-Type: {UPLOAD_TYPES[ext]}\r\n\r\n').encode('ascii')
    raw = head + data + f'\r\n--{boundary}--\r\n'.encode('ascii')
    r = api('POST', '/video/v1/assets', key, raw=raw, content_type='multipart/form-data; boundary=' + boundary, timeout=120)
    url = r.get('url') if isinstance(r, dict) else None
    if not url:
        raise ApiError(200, 'no_asset_url', '')
    return str(url)


def media_url(key, item):
    item = item.strip()
    if item.startswith('https://'):
        return item
    if item.startswith('http://'):
        raise UsageError('参考图链接要用 https 地址，或者给本地文件路径。')
    path = pathlib.Path(item).expanduser()
    if not path.is_file():
        raise UsageError(f'找不到图片文件：{item}')
    return upload_asset(key, path)


def video_catalog_url():
    # 本机测试（NYCATAI_BASE_URL 指向本机）时从测试服务取目录，线上从门户取
    parsed = urllib.parse.urlparse(base_url())
    if parsed.hostname in ('localhost', '127.0.0.1', '::1'):
        return base_url() + '/video-catalog.json'
    return f'{PORTAL}/video-catalog.json'


def lock_face_must_be_off(model):
    """带参考图 / 首帧时，这个型号是否必须显式传 lock_face: false。"""
    if model.startswith(NO_LOCK_FACE_PREFIXES):
        return True
    req = urllib.request.Request(video_catalog_url(), headers={'User-Agent': 'nycatai-skill/' + VERSION})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            cat = json.loads(resp.read().decode('utf-8'))
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
        debug(f'取视频目录失败 {e!r}')
        return False
    for s in cat.get('skus') or [] if isinstance(cat, dict) else []:
        if isinstance(s, dict) and s.get('model') == model:
            lf = (s.get('caps') or {}).get('lock_face')
            return isinstance(lf, dict) and lf.get('allowed') is False
    return False


def save_video(key, tid, out_dir):
    """下载成片。接口跳转到别的地址时不带密钥。成功返回本地路径。"""
    url = base_url() + '/video/v1/videos/' + urllib.parse.quote(tid, safe='') + '/content'
    api_host = urllib.parse.urlparse(url).netloc
    plain = urllib.request.build_opener()
    for _ in range(5):
        parsed = urllib.parse.urlparse(url)
        same = parsed.netloc == api_host
        if not same and parsed.scheme != 'https':
            debug('成片地址不是 https，不下载')
            return None
        headers = {'User-Agent': 'nycatai-skill/' + VERSION}
        if same:
            headers['Authorization'] = 'Bearer ' + key
        try:
            resp = (_api_opener if same else plain).open(urllib.request.Request(url, headers=headers), timeout=300)
        except urllib.error.HTTPError as e:
            loc = e.headers.get('Location') if e.code in (301, 302, 303, 307, 308) else None
            if loc and same:
                url = urllib.parse.urljoin(url, loc)
                continue
            debug(f'下载成片 HTTP {e.code}')
            return None
        except (urllib.error.URLError, OSError) as e:
            debug(f'下载成片失败 {e!r}')
            return None
        with resp:
            ctype = resp.headers.get('Content-Type', '').lower()
            if 'json' in ctype or 'text/' in ctype:
                debug(f'下载成片拿到的是 {ctype}')
                return None
            folder = pathlib.Path(out_dir).expanduser()
            folder.mkdir(parents=True, exist_ok=True)
            path = unique_path(folder, 'nycatai-' + time.strftime('%Y%m%d-%H%M%S'), '.mp4')
            tmp = path.with_name(path.name + '.part')
            try:
                with open(str(tmp), 'wb') as f:
                    shutil.copyfileobj(resp, f, 1024 * 1024)
            except (OSError, http.client.HTTPException) as e:
                debug(f'写入成片失败 {e!r}')
                try:
                    tmp.unlink()
                except OSError:
                    pass
                return None
            os.replace(str(tmp), str(path))
            return path.resolve()
    return None


def wait_videos(key, task_ids, out_dir, wait):
    deadline = time.time() + max(wait, 0)
    pending = list(task_ids)
    failed = 0
    net_errors = 0
    while pending:
        for tid in list(pending):
            try:
                r = api('GET', '/video/v1/videos/' + urllib.parse.quote(tid, safe=''), key, timeout=60)
                net_errors = 0
            except NetError:
                net_errors += 1
                if net_errors >= 5:
                    say('连不上纽猫服务，暂停等待。网络恢复后运行：video-result ' + ' '.join(pending))
                    return EXIT_PENDING
                continue
            except ApiError as e:
                if e.status == 404:
                    say(f'任务 {tid} 不存在或已过期。')
                    pending.remove(tid)
                    failed += 1
                    continue
                say(f'任务 {tid} 查询失败：' + friendly(e))
                return EXIT_ERR
            r = r if isinstance(r, dict) else {}
            status = str(r.get('status') or '').lower()
            if status in ('completed', 'succeeded'):
                path = save_video(key, tid, out_dir)
                if path:
                    say(f'已保存：{path}')
                    say('成片在服务端保留约 24 小时，需要的话请另存。')
                else:
                    say(f'视频已生成，但下载失败。24 小时内可以再运行 video-result {tid} 重新下载，或到 {PORTAL}/media 下载。')
                    failed += 1
                pending.remove(tid)
            elif status in ('failed', 'cancelled'):
                err = r.get('error')
                raw = err.get('message') if isinstance(err, dict) else (err or r.get('fail_reason') or '')
                debug(f'任务 {tid} 失败原文：{str(raw)[:300]!r}')
                detail = safe_text(str(raw))
                say(f'任务 {tid} 生成失败，费用自动退还。' + (f'原因：{detail}' if detail else ''))
                if '审核' in detail:
                    say('审核偶有误判，原样重试一次通常就能过；也可以调整提示词或参考图。')
                pending.remove(tid)
                failed += 1
            else:
                debug(f'任务 {tid} 状态 {status} 进度 {r.get("progress")}')
        if not pending:
            break
        if time.time() + VIDEO_POLL_INTERVAL > deadline:
            say('还在生成，先不等了。不要重新提交（会重复扣费），稍后运行：')
            say('  video-result ' + ' '.join(pending))
            return EXIT_PENDING
        time.sleep(VIDEO_POLL_INTERVAL)
    return EXIT_ERR if failed == len(task_ids) else EXIT_OK


def cmd_video(args):
    prompt = args.prompt.strip()
    if not prompt:
        say('提示词是空的。')
        return EXIT_ERR
    if not 1 <= args.seconds <= 30:
        say('时长要在 1 到 30 秒之间（各型号的范围不同，见 ' + f'{PORTAL}/docs/video ）。')
        return EXIT_ERR
    extra = {}
    if args.extra:
        try:
            extra = json.loads(args.extra)
        except ValueError:
            extra = None
        if not isinstance(extra, dict):
            say('--extra 要写成 JSON 对象，例如 {"lock_face": false}')
            return EXIT_ERR

    estimate = None
    try:
        estimate = video_estimate(fetch_pricing(), args.model, args.seconds)
        if estimate is None:
            say(f'价目里没有视频型号 {args.model}。运行 models --group video 查看在售型号。')
            return EXIT_ERR
    except (ApiError, NetError) as e:
        if args.dry_run:
            say('取不到价目：' + friendly(e))
            return EXIT_ERR
        debug(f'取价目失败 {e!r}')
    if args.dry_run:
        say(f'{args.model}，{args.seconds} 秒：预计扣费 {estimate}。没有提交，也没有扣费。')
        return EXIT_OK

    key = require_key()
    body = {'model': args.model, 'prompt': prompt, 'duration': args.seconds}
    if args.ratio:
        body['aspect_ratio' if args.model.startswith(('minimax-', 'kling-')) else 'ratio'] = args.ratio
    try:
        refs = [media_url(key, x) for x in args.image or []]
        if refs:
            body['reference_image_urls'] = refs
        if args.first_frame:
            body['first_frame_url'] = media_url(key, args.first_frame)
    except UsageError as e:
        say(str(e))
        return EXIT_ERR
    except (ApiError, NetError) as e:
        say('参考图上传失败：' + friendly(e))
        return EXIT_ERR
    if (args.image or args.first_frame) and 'lock_face' not in extra and lock_face_must_be_off(args.model):
        extra['lock_face'] = False
        say(f'{args.model} 带参考图时要显式关掉锁脸，已自动加上 lock_face: false（不加会报参数错误）。')
    body.update(extra)

    say(f'正在提交视频任务（{args.model}，{args.seconds} 秒' + (f'，预计扣费 {estimate}' if estimate else '') + '）……')
    try:
        r = api('POST', '/video/v1/videos', key, body, timeout=120)
    except NetError:
        say(f'提交时网络中断，任务可能已经受理并扣费。不要直接重新提交，先到 {PORTAL}/media 媒体工作台查看。')
        return EXIT_ERR
    except ApiError as e:
        if 'submission_unconfirmed' in (e.code + ' ' + e.message).lower():
            say(f'提交结果还没确认，任务可能已经受理并扣费。不要重新提交，稍后到 {PORTAL}/media 媒体工作台查看。')
            return EXIT_ERR
        say('提交失败：' + friendly(e))
        return EXIT_ERR
    tid = (r.get('id') or r.get('task_id')) if isinstance(r, dict) else None
    if not tid:
        say(f'提交后没有拿到任务号。不要直接重新提交，先到 {PORTAL}/media 媒体工作台查看。')
        return EXIT_ERR
    say(f'已提交，任务号：{tid}。视频一般要 2–6 分钟，高峰时更久。')
    return wait_videos(key, [str(tid)], args.out, args.wait)


def cmd_video_result(args):
    key = require_key()
    return wait_videos(key, args.task_ids, args.out, args.wait)


# ---------- 对话 ----------

SENSITIVE_NAME_RE = re.compile(
    r'^(\.env|\.netrc|\.npmrc|\.pypirc|id_rsa|id_dsa|id_ecdsa|id_ed25519)|\.(pem|key|p12|pfx|keystore|jks)$'
    r'|credential|secret|password', re.I)


def sensitive_file(path):
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    home = pathlib.Path.home()
    for d in (CONFIG_DIR, home / '.ssh', home / '.aws', home / '.gnupg', home / '.docker'):
        try:
            resolved.relative_to(d.resolve())
            return True
        except (ValueError, OSError):
            pass
    return bool(SENSITIVE_NAME_RE.search(path.name))


def read_stdin_text():
    # agent 多按 UTF-8 写管道；不是 UTF-8 时再按系统编码解（如中文 Windows 的 GBK）
    data = sys.stdin.buffer.read()
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False) or 'utf-8', errors='replace')


def chat_content(args):
    prompt = read_stdin_text() if args.prompt == '-' else args.prompt
    prompt = prompt.strip()
    if not prompt:
        raise UsageError('问题是空的。')
    parts = [prompt]
    total = 0
    for item in args.file or []:
        path = pathlib.Path(item).expanduser()
        if sensitive_file(path):
            raise UsageError(f'{path.name} 看起来是密钥、凭据或配置文件，不会发送。')
        try:
            data = path.read_bytes()
        except OSError:
            raise UsageError(f'读不了文件：{item}')
        if len(data) > CHAT_FILE_LIMIT:
            raise UsageError(f'{path.name} 超过 200 KB，请只挑相关的部分。')
        total += len(data)
        if total > CHAT_TOTAL_LIMIT:
            raise UsageError('附带的文件合计超过 500 KB，请减少文件。')
        if b'\x00' in data[:4096]:
            raise UsageError(f'{path.name} 不是文本文件。')
        parts.append(f'文件 {path.name}：\n```\n{data.decode("utf-8", errors="replace")}\n```')
    return '\n\n'.join(parts)


def stream_chat(key, group, body, timeout=180):
    """流式调用，边收边打印正文。返回 (有没有正文, usage, finish_reason, 中途错误)。"""
    url = base_url() + f'/{group}/v1/chat/completions'
    headers = {'User-Agent': 'nycatai-skill/' + VERSION, 'Accept': 'text/event-stream',
               'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key}
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                 headers=headers, method='POST')
    try:
        resp = _api_opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        code, message = parse_error(e.read() or b'')
        debug(f'POST /{group}/v1/chat/completions -> HTTP {e.code} code={code!r} message={message[:300]!r}')
        raise ApiError(e.code, code, message)
    except (urllib.error.URLError, OSError) as e:
        debug(f'POST /{group}/v1/chat/completions -> 网络错误 {e!r}')
        raise NetError(str(getattr(e, 'reason', e)))
    got, usage, finish, err = False, None, '', None
    with resp:
        if 'text/event-stream' not in resp.headers.get('Content-Type', ''):
            try:
                data = json.loads(resp.read().decode('utf-8'))
            except (ValueError, OSError, http.client.HTTPException):
                raise ApiError(resp.status, 'bad_response', '')
            ch = (data.get('choices') or [{}])[0] if isinstance(data, dict) else {}
            text = (ch.get('message') or {}).get('content') or ''
            if text:
                sys.stdout.write(text)
                got = True
            return got, data.get('usage') if isinstance(data, dict) else None, ch.get('finish_reason') or '', None
        try:
            for raw_line in resp:
                line = raw_line.decode('utf-8', errors='replace').strip()
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    break
                try:
                    obj = json.loads(payload)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get('error'):
                    e = obj['error']
                    code = str(e.get('code') or '') if isinstance(e, dict) else ''
                    msg = str(e.get('message') or '') if isinstance(e, dict) else str(e)
                    debug(f'流中报错 code={code!r} message={msg[:300]!r}')
                    err = ApiError(502, code, msg)
                    break
                if obj.get('usage'):
                    usage = obj['usage']
                for ch in obj.get('choices') or []:
                    piece = (ch.get('delta') or {}).get('content')
                    if piece:
                        sys.stdout.write(piece)
                        sys.stdout.flush()
                        got = True
                    if ch.get('finish_reason'):
                        finish = ch['finish_reason']
        except (OSError, http.client.HTTPException) as e:
            debug(f'流中断 {e!r}')
            err = NetError(str(e))
    return got, usage, finish, err


def cmd_chat(args):
    group = args.group.strip().lower()
    if not GROUP_RE.match(group) or group in HIDDEN_GROUPS:
        say('分组名不对。运行 models 查看可用分组。')
        return EXIT_ERR
    model = (args.model or GROUP_DEFAULT_CHAT_MODELS.get(group) or '').strip()
    if not model:
        say(f'分组 {group} 没有默认型号。先运行 models --group {group} 选一个，再用 --model 指定。')
        return EXIT_ERR
    if not 256 <= args.max_tokens <= 128000:
        say('--max-tokens 要在 256 到 128000 之间。')
        return EXIT_ERR
    key = require_key()
    try:
        content = chat_content(args)
    except UsageError as e:
        say(str(e))
        return EXIT_ERR
    messages = [{'role': 'system', 'content': args.system}] if args.system else []
    messages.append({'role': 'user', 'content': content})
    body = {'model': model, 'messages': messages, 'stream': True,
            'stream_options': {'include_usage': True}, 'max_completion_tokens': args.max_tokens}
    if args.effort:
        body['reasoning_effort'] = args.effort

    say(f'【纽猫 {group} 分组 · {model} 的回答】')
    try:
        got, usage, finish, err = stream_chat(key, group, body)
    except (ApiError, NetError) as e:
        say('调用失败：' + friendly(e))
        if isinstance(e, ApiError) and ('model_not_found' in e.code.lower() or 'no available' in e.message.lower()):
            say(f'先核对型号名：models --group {group}')
        return EXIT_ERR
    if got:
        say()
    if err is not None:
        say('（回答中途断开，上面是已收到的部分。）' if got else '调用失败：' + friendly(err))
        return EXIT_ERR
    if not got:
        say('模型没有返回正文。' + ('长度上限可能被推理用完了，可以加大 --max-tokens 再问。' if finish == 'length'
                                 else '可以换个说法或换个型号再试。'))
        return EXIT_ERR
    if finish == 'length':
        say('（回答达到长度上限被截断，可以加大 --max-tokens，或让模型分段回答。）')
    if isinstance(usage, dict):
        say(f'—— 用量：输入 {usage.get("prompt_tokens", "?")} tokens，输出 {usage.get("completion_tokens", "?")} tokens。'
            f'按 token 计费，单价见 models --group {group}')
    return EXIT_OK


def main(argv=None):
    global DEBUG
    setup_output()
    p = argparse.ArgumentParser(prog='nycatai.py', description='纽猫 NYCATAI：生图、生视频、调用对话模型（Skill 简易测试版）')
    p.add_argument('--debug', action='store_true', help='把接口原始状态码和报错打印到 stderr（不含密钥）')
    sub = p.add_subparsers(dest='cmd', metavar='命令')

    pc = sub.add_parser('connect', help='一步接入：打开登录页，弹出终端窗口让用户粘贴密钥')
    pc.add_argument('--wait', type=int, default=DEFAULT_WAIT, help=f'最多等用户粘贴多少秒，默认 {DEFAULT_WAIT}')
    pc.add_argument('--no-browser', action='store_true', help='不自动打开浏览器')
    pc.add_argument('--no-window', action='store_true', help='不弹出终端窗口，改为提示用户自己运行 login')
    pc.set_defaults(func=cmd_connect)
    sub.add_parser('signup', help='打印注册、充值、复制密钥的步骤').set_defaults(func=cmd_signup)
    pl = sub.add_parser('login', help='保存密钥（在自己的终端里运行）')
    pl.add_argument('--window', action='store_true', help=argparse.SUPPRESS)
    pl.set_defaults(func=cmd_login)
    sub.add_parser('logout', help='删除保存的密钥').set_defaults(func=cmd_logout)
    sub.add_parser('check', help='检查密钥和剩余额度').set_defaults(func=cmd_check)

    pi = sub.add_parser('image', help='生图并保存到本地')
    pi.add_argument('prompt', help='提示词')
    pi.add_argument('--model', default=DEFAULT_MODEL, help=f'型号，默认 {DEFAULT_MODEL}')
    pi.add_argument('--size', help=f'尺寸（宽x高），不写时文生图用 {DEFAULT_SIZE}、图生图跟随参考图比例；'
                    '默认型号只出 1:1 / 3:2（1536x1024）/ 2:3（1024x1536），其他比例换型号（models --group image）')
    pi.add_argument('--image', action='append', help='参考图（图生图 / 垫图改图）：本地 png/jpg/webp 路径或 https 链接，可写多次')
    pi.add_argument('--n', type=int, default=1, help='张数 1–4，默认 1（按张计费）')
    pi.add_argument('--out', default='nycatai-images', help='保存目录，默认 ./nycatai-images')
    pi.add_argument('--wait', type=int, default=DEFAULT_WAIT, help=f'最多等多少秒，默认 {DEFAULT_WAIT}')
    pi.add_argument('--sync', action='store_true', help='改用同步接口（一次请求等到出图）')
    pi.set_defaults(func=cmd_image)

    pr = sub.add_parser('result', help='继续等还没出图的任务')
    pr.add_argument('task_ids', nargs='+', help='任务号，可以写多个')
    pr.add_argument('--out', default='nycatai-images', help='保存目录，默认 ./nycatai-images')
    pr.add_argument('--wait', type=int, default=DEFAULT_WAIT, help=f'最多等多少秒，默认 {DEFAULT_WAIT}')
    pr.set_defaults(func=cmd_result)

    pm = sub.add_parser('models', help='查看分组、型号和挂牌价（公开价目，不需要密钥）')
    pm.add_argument('--group', help='只看这个分组的型号和价格')
    pm.add_argument('--kind', choices=['chat', 'image', 'video'], help='只看对话 / 生图 / 视频')
    pm.set_defaults(func=cmd_models)

    pv = sub.add_parser('video', help='生视频并保存到本地')
    pv.add_argument('prompt', help='提示词')
    pv.add_argument('--model', default=DEFAULT_VIDEO_MODEL, help=f'型号，默认 {DEFAULT_VIDEO_MODEL}')
    pv.add_argument('--seconds', type=int, default=DEFAULT_VIDEO_SECONDS, help=f'时长（秒），默认 {DEFAULT_VIDEO_SECONDS}')
    pv.add_argument('--ratio', default=DEFAULT_VIDEO_RATIO, help=f'宽高比，如 16:9、9:16、1:1，默认 {DEFAULT_VIDEO_RATIO}')
    pv.add_argument('--image', action='append', help='参考图：本地 png/jpg/webp 路径或 https 链接，可写多次')
    pv.add_argument('--first-frame', help='首帧图：本地路径或 https 链接')
    pv.add_argument('--extra', help='追加的 JSON 参数，例如 {"lock_face": false}')
    pv.add_argument('--out', default='nycatai-videos', help='保存目录，默认 ./nycatai-videos')
    pv.add_argument('--wait', type=int, default=DEFAULT_WAIT, help=f'最多等多少秒，默认 {DEFAULT_WAIT}')
    pv.add_argument('--dry-run', action='store_true', help='只估价，不提交、不扣费（不需要密钥）')
    pv.set_defaults(func=cmd_video)

    pvr = sub.add_parser('video-result', help='继续等还没出片的视频任务')
    pvr.add_argument('task_ids', nargs='+', help='任务号，可以写多个')
    pvr.add_argument('--out', default='nycatai-videos', help='保存目录，默认 ./nycatai-videos')
    pvr.add_argument('--wait', type=int, default=DEFAULT_WAIT, help=f'最多等多少秒，默认 {DEFAULT_WAIT}')
    pvr.set_defaults(func=cmd_video_result)

    pch = sub.add_parser('chat', help='把问题交给指定分组的对话模型，打印回答')
    pch.add_argument('prompt', help='问题；写 - 表示从标准输入读')
    pch.add_argument('--group', default=DEFAULT_CHAT_GROUP, help=f'分组，默认 {DEFAULT_CHAT_GROUP}；运行 models 查看全部')
    pch.add_argument('--model', help='型号；不写就用分组的默认型号')
    pch.add_argument('--file', action='append', help='附带的文本文件，可写多次（单个不超过 200 KB）')
    pch.add_argument('--system', help='系统提示')
    pch.add_argument('--max-tokens', type=int, default=DEFAULT_MAX_TOKENS, help=f'回答长度上限（含推理），默认 {DEFAULT_MAX_TOKENS}')
    pch.add_argument('--effort', choices=['low', 'medium', 'high'], help='推理强度（型号支持时生效）')
    pch.set_defaults(func=cmd_chat)

    args = p.parse_args(argv)
    DEBUG = args.debug
    if not getattr(args, 'func', None):
        p.print_help()
        return EXIT_ERR
    try:
        return args.func(args)
    except KeyboardInterrupt:
        say('已中断。已经提交的任务仍会继续生成，图片用 result、视频用 video-result 查。')
        return EXIT_ERR


if __name__ == '__main__':
    sys.exit(main())
