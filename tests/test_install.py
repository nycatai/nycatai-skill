"""测试 install.py：用本机 HTTP 服务模拟一条命令安装，各种客户端目录情况都用临时目录。不访问网络。

用法：python -I tests/test_install.py（先运行 build.py 生成 install.py）
"""
import functools
import http.server
import os
import pathlib
import subprocess
import sys
import tempfile
import threading

sys.stdout.reconfigure(encoding='utf-8')
ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL = ROOT / 'skills' / 'nycatai'

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f'http://127.0.0.1:{srv.server_address[1]}/install.py'
ONE_LINER = f"import urllib.request as u;exec(u.urlopen('{URL}').read())"

results = []


def env_for(home):
    env = {k: v for k, v in os.environ.items() if k not in ('NYCATAI_API_KEY', 'NYCATAI_SKILL_DIR', 'PYTHONIOENCODING')}
    env.update({'HOME': str(home), 'USERPROFILE': str(home)})
    return env


def run(name, args, home, expect, must=()):
    p = subprocess.run([sys.executable] + args, capture_output=True, env=env_for(home))
    out = p.stdout.decode('utf-8') + p.stderr.decode('utf-8')
    ok = p.returncode == expect and all(m in out for m in must)
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} {name}: rc={p.returncode}")
    if not ok:
        print('  ' + out.replace('\n', '\n  '))
    return out


def same_as_source(folder):
    return all((folder / f.relative_to(SKILL)).read_bytes() == f.read_bytes()
               for f in SKILL.rglob('*') if f.is_file() and '__pycache__' not in f.parts)


def check(name, cond):
    results.append(bool(cond))
    print(f"{'PASS' if cond else 'FAIL'} {name}")


# 1. 一条命令：两个客户端都装上
home = pathlib.Path(tempfile.mkdtemp())
(home / '.claude').mkdir()
(home / '.cursor').mkdir()
run('一条命令装到两个客户端', ['-c', ONE_LINER], home, 0, ['Claude Code', 'Cursor', '下一步'])
check('  Claude Code 目录内容与源文件一致', same_as_source(home / '.claude' / 'skills' / 'nycatai'))
check('  Cursor 目录内容与源文件一致', same_as_source(home / '.cursor' / 'skills' / 'nycatai'))
run('重复运行显示已更新', ['-c', ONE_LINER], home, 0, ['已更新'])
run('装好的脚本能运行（无密钥退出码 2）', [str(home / '.claude' / 'skills' / 'nycatai' / 'scripts' / 'nycatai.py'), 'check'], home, 2, ['还没有配置纽猫密钥'])

# 2. 同名但不是本 Skill 的文件夹不覆盖
home = pathlib.Path(tempfile.mkdtemp())
(home / '.codex').mkdir()
other = home / '.agents' / 'skills' / 'nycatai'
other.mkdir(parents=True)
(other / 'SKILL.md').write_text('---\nname: nycatai\ndescription: 别人的\n---\n', encoding='utf-8')
run('同名的别人的 Skill 不覆盖', ['-c', ONE_LINER], home, 1, ['没有覆盖'])
check('  原文件未被改动', 'description: 别人的' in (other / 'SKILL.md').read_text(encoding='utf-8'))

# 3. 没认出客户端：装到通用目录
home = pathlib.Path(tempfile.mkdtemp())
run('没认出客户端时装到通用目录', ['-c', ONE_LINER], home, 0, ['通用目录'])
check('  通用目录内容与源文件一致', same_as_source(home / '.agents' / 'skills' / 'nycatai'))

# 4. 下载后用 --dir 指定目录
home = pathlib.Path(tempfile.mkdtemp())
target = home / 'my-skills'
run('--dir 指定目录', [str(ROOT / 'install.py'), '--dir', str(target)], home, 0, ['指定目录'])
check('  指定目录内容与源文件一致', same_as_source(target / 'nycatai'))

srv.shutdown()
print('全部通过' if all(results) else f'有失败：{results.count(False)} 项')
sys.exit(0 if all(results) else 1)
