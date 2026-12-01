#!/usr/bin/env python3
"""纽猫 NYCATAI 生图脚本（Skill 简易测试版，只用 Python 标准库，需要 3.8+）。

用法：
    nycatai.py signup                      打印注册、充值、建密钥的步骤
    nycatai.py login                       在自己的终端里运行：隐藏输入密钥，校验后保存
    nycatai.py logout                      删除保存的密钥
    nycatai.py check                       检查密钥能不能用、还剩多少额度
    nycatai.py image "提示词" [选项]        生图并保存到本地
    nycatai.py result <任务号> [...]        继续等还没出图的任务

密钥读取顺序：环境变量 NYCATAI_API_KEY → ~/.nycatai/config.json。脚本不打印密钥。

退出码：0 成功；1 出错；2 没有密钥；3 还在生成（稍后用 result 继续等）。
"""

import argparse
import getpass
import json
import os
import pathlib
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = '0.1.0'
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

EXIT_OK, EXIT_ERR, EXIT_NO_KEY, EXIT_PENDING = 0, 1, 2, 3

# 接口报错原文默认不透传，只放行文档里写明的参数类提示；其余按状态码换成固定说法
SAFE_PREFIXES = ('该型号不支持', 'n must be between')

DEBUG = False


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code or ''
        self.message = message or ''


class NetError(Exception):
    pass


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
        say('保存的密钥文件读不了，请重新运行 login。')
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


def api(method, path, key, body=None, timeout=60):
    url = base_url() + path
    headers = {'User-Agent': 'nycatai-skill/' + VERSION, 'Accept': 'application/json'}
    data = None
    if body is not None:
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


def friendly(err):
    if isinstance(err, NetError):
        return '连不上纽猫服务，请检查网络后再试。'
    s, code, msg = err.status, err.code.lower(), err.message
    both = code + ' ' + msg.lower()
    if s == 401:
        return f'密钥无效、已停用或已过期。到 {PORTAL}/api-keys 检查，或重新运行 login。'
    if 'quota' in both or '额度' in msg or '余额' in msg:
        return (f'额度不足：账户余额或这把密钥的额度不够。到 {PORTAL}/redeem 充值，'
                        f'或到 {PORTAL}/api-keys 调高这把密钥的额度。')
    if s == 429:
        return '请求太频繁，稍等一会儿再试。'
    if 'model_not_found' in both or 'no available' in both or '不可用' in msg:
        return '该型号暂时不可用，换个型号或稍后再试。'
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
        say('还没有配置纽猫密钥。')
        say('先运行 signup 查看注册和建密钥的步骤；拿到密钥后，在自己的终端里运行 login 保存，')
        say('或者设置环境变量 NYCATAI_API_KEY。请不要把密钥发到对话里。')
        sys.exit(EXIT_NO_KEY)
    return key


# ---------- 命令 ----------

def cmd_signup(_args):
    script = pathlib.Path(__file__).resolve()
    say('接入纽猫 NYCATAI 生图，需要用户本人完成以下几步：')
    say()
    say(f'1. 注册：打开 {PORTAL}/auth/register ，填用户名和邮箱，收邮箱验证码，通过人机验证。')
    say('   已有账户的直接登录。')
    say(f'2. 充值：打开 {PORTAL}/redeem 「兑换与购买」，购买或兑换额度。生图按张计费，')
    say(f'   价格见 {PORTAL}/docs/image 。')
    say(f'3. 建密钥：打开 {PORTAL}/api-keys 「API 密钥」，新建一把。建议：')
    say('   - 名称写“Agent 生图”，方便以后认出来、一键停用；')
    say('   - 额度选“限额”，先填一个小数目（例如 5）；')
    say(f'   - “限制模型”可以只勾 {DEFAULT_MODEL}。')
    say('   建好后复制密钥。')
    say('4. 保存密钥：在你自己的终端里运行下面这条命令，按提示粘贴（输入时不显示）：')
    say(f'   python "{script}" login')
    say('   也可以改为设置环境变量 NYCATAI_API_KEY。')
    say()
    say('请不要把密钥贴到对话里。完成后告诉我“好了”，我会先检查密钥再生图。')
    return EXIT_OK


def cmd_login(_args):
    if os.environ.get('NYCATAI_API_KEY', '').strip():
        say('提示：当前已设置环境变量 NYCATAI_API_KEY，脚本会优先用它，而不是这里保存的密钥。')
    if sys.stdin.isatty():
        key = getpass.getpass('粘贴纽猫密钥（输入不显示），回车确认：')
    else:
        key = sys.stdin.readline()
    key = key.strip()
    if not key:
        say('没有收到密钥，未保存。')
        return EXIT_ERR
    if any(c.isspace() for c in key):
        say('密钥里不该有空格或换行，请重新复制后再试。未保存。')
        return EXIT_ERR
    try:
        api('GET', '/v1/dashboard/billing/subscription', key)
    except ApiError as e:
        if e.status == 401:
            say('这把密钥无效或已停用，未保存。请到 API 密钥页确认后重试。')
            return EXIT_ERR
        say('密钥暂时校验不了（' + friendly(e) + '），先保存，稍后运行 check 再确认。')
    except NetError as e:
        say('密钥暂时校验不了（' + friendly(e) + '），先保存，稍后运行 check 再确认。')
    save_key(key)
    say(f'已保存到 {CONFIG_FILE}（只有你的用户能读）。')
    return EXIT_OK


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
        return EXIT_ERR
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


def report_images(urls, out_dir, tag):
    folder = pathlib.Path(out_dir).expanduser()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    for i, url in enumerate(urls, 1):
        stem = f'nycatai-{stamp}' + (f'-{tag}' if tag else '') + (f'-{i}' if len(urls) > 1 else '')
        path = download(url, folder, stem)
        if path:
            say(f'已保存：{path.resolve()}')
        else:
            say('图片下载失败，可以用浏览器打开下面的链接保存。')
        say(f'图片链接（约 2 小时后失效）：{url}')


def submit_async(key, body):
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
                urls = [x.get('url') for x in (d.get('data') or []) if isinstance(x, dict) and x.get('url')]
                if urls:
                    report_images(urls, out_dir, str(task_ids.index(tid) + 1) if len(task_ids) > 1 else '')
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
    body = {'model': args.model, 'prompt': prompt, 'size': args.size}

    if args.sync:
        body.update({'n': args.n, 'response_format': 'url'})
        say(f'正在生成 {args.n} 张（同步，可能要一两分钟）……')
        try:
            r = api('POST', '/image/v1/images/generations', key, body, timeout=300)
        except (ApiError, NetError) as e:
            say('生成失败：' + friendly(e))
            if isinstance(e, NetError):
                say('注意：网络中断时可能已经出图并扣费，先到用量页核对再决定是否重试。')
            return EXIT_ERR
        urls = [x.get('url') for x in (r.get('data') or []) if isinstance(x, dict) and x.get('url')]
        if not urls:
            say('返回里没有图片链接。')
            return EXIT_ERR
        report_images(urls, args.out, '')
        return EXIT_OK

    # 异步：一个任务出一张，多张就提交多个任务
    body['n'] = 1
    task_ids = []
    for i in range(args.n):
        try:
            task_ids.append(submit_async(key, body))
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


def main(argv=None):
    global DEBUG
    setup_output()
    p = argparse.ArgumentParser(prog='nycatai.py', description='纽猫 NYCATAI 生图（Skill 简易测试版）')
    p.add_argument('--debug', action='store_true', help='把接口原始状态码和报错打印到 stderr（不含密钥）')
    sub = p.add_subparsers(dest='cmd', metavar='命令')

    sub.add_parser('signup', help='打印注册、充值、建密钥的步骤').set_defaults(func=cmd_signup)
    sub.add_parser('login', help='保存密钥（在自己的终端里运行）').set_defaults(func=cmd_login)
    sub.add_parser('logout', help='删除保存的密钥').set_defaults(func=cmd_logout)
    sub.add_parser('check', help='检查密钥和剩余额度').set_defaults(func=cmd_check)

    pi = sub.add_parser('image', help='生图并保存到本地')
    pi.add_argument('prompt', help='提示词')
    pi.add_argument('--model', default=DEFAULT_MODEL, help=f'型号，默认 {DEFAULT_MODEL}')
    pi.add_argument('--size', default=DEFAULT_SIZE, help='尺寸，决定比例：1024x1024 方图、1536x1024 横图、1024x1536 竖图')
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

    args = p.parse_args(argv)
    DEBUG = args.debug
    if not getattr(args, 'func', None):
        p.print_help()
        return EXIT_ERR
    try:
        return args.func(args)
    except KeyboardInterrupt:
        say('已中断。已经提交的任务仍会继续生成，可以用 result 查。')
        return EXIT_ERR


if __name__ == '__main__':
    sys.exit(main())
