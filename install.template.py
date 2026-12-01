# 纽猫 NYCATAI 生图 Skill 安装脚本 __VERSION__
# 本文件由 build.py 生成，Skill 文件以 base64 内嵌在下方，不再另外下载。请勿手改。
#
# 一条命令安装（Windows 把 python3 换成 python）：
#   python3 -c "import urllib.request as u;exec(u.urlopen('__INSTALL_URL__').read())"
# 或者下载本文件后运行：
#   python3 install.py [--dir 目标Skill目录]
#
# 做的事：找到本机已装 AI 客户端的 Skill 目录，写入 nycatai/SKILL.md 和 nycatai/scripts/nycatai.py。
# 不联网、不读写密钥、不改客户端配置。

import base64
import hashlib
import os
import pathlib
import sys

VERSION = '__VERSION__'
NAME = 'nycatai'
FILES = __FILES__


def say(text=''):
    print(text, flush=True)


def setup_output():
    if os.environ.get('PYTHONIOENCODING'):
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


def clients(home):
    # (客户端, 判定已安装的目录, 用户级 Skill 目录)
    return [
        ('Claude Code', home / '.claude', home / '.claude' / 'skills'),
        ('Codex', home / '.codex', home / '.agents' / 'skills'),
        ('Cursor', home / '.cursor', home / '.cursor' / 'skills'),
        ('TRAE', home / '.trae', home / '.trae' / 'skills'),
        ('TRAE CN', home / '.trae-cn', home / '.trae-cn' / 'skills'),
        ('Qoder', home / '.qoder', home / '.qoder' / 'skills'),
        ('Qoder CN', home / '.qoder-cn', home / '.qoder-cn' / 'skills'),
        ('CodeBuddy', home / '.codebuddy', home / '.codebuddy' / 'skills'),
        ('Kimi Code', home / '.kimi-code', home / '.kimi-code' / 'skills'),
        ('OpenCode', home / '.config' / 'opencode', home / '.config' / 'opencode' / 'skills'),
        ('OpenClaw', home / '.openclaw', home / '.openclaw' / 'skills'),
    ]


def target_dirs():
    argv = sys.argv[1:] if sys.argv and sys.argv[0] != '-c' else []
    if '--dir' in argv:
        i = argv.index('--dir')
        if i + 1 < len(argv):
            return [('指定目录', pathlib.Path(argv[i + 1]).expanduser())]
    env_dir = os.environ.get('NYCATAI_SKILL_DIR', '').strip()
    if env_dir:
        return [('指定目录', pathlib.Path(env_dir).expanduser())]
    home = pathlib.Path.home()
    found, seen = [], set()
    for label, marker, skills in clients(home):
        if marker.is_dir() and skills not in seen:
            found.append((label, skills))
            seen.add(skills)
    if not found:
        found.append(('通用目录', home / '.agents' / 'skills'))
    return found


def is_ours(folder):
    skill_md = folder / 'SKILL.md'
    if not skill_md.exists():
        return not any(folder.iterdir()) if folder.is_dir() else True
    try:
        head = skill_md.read_text(encoding='utf-8', errors='replace')[:400]
    except OSError:
        return False
    return 'name: nycatai' in head and 'NYCATAI' in head


def write_skill(folder):
    for rel, b64 in FILES.items():
        data = base64.b64decode(b64)
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_bytes(data)
        os.replace(str(tmp), str(path))
        if rel.endswith('.py'):
            try:
                os.chmod(str(path), 0o755)
            except OSError:
                pass
        if hashlib.sha256(path.read_bytes()).hexdigest() != hashlib.sha256(data).hexdigest():
            raise OSError('写入后校验不一致：' + str(path))


def main():
    setup_output()
    if sys.version_info < (3, 8):
        say('需要 Python 3.8 或更高版本，请先升级 Python。')
        return 1
    done, skipped = [], []
    for label, skills in target_dirs():
        folder = skills / NAME
        if folder.exists() and not is_ours(folder):
            skipped.append((label, folder))
            continue
        try:
            existed = (folder / 'SKILL.md').exists()
            write_skill(folder)
            done.append((label, folder, existed))
        except OSError as e:
            say(f'{label}：写入失败（{e}）')
    if done:
        say(f'纽猫 NYCATAI 生图 Skill {VERSION} 已安装：')
        for label, folder, existed in done:
            say(f'  - {label}：{folder}' + ('（已更新）' if existed else ''))
    for label, folder in skipped:
        say(f'  - {label}：{folder} 已有同名但不是本 Skill 的文件夹，没有覆盖')
    if not done:
        say('没有装上。可以用 --dir 指定你的客户端读取 Skill 的目录后重试。')
        return 1
    if any(label == '通用目录' for label, _, _ in done):
        say('没有认出你用的 AI 客户端，先装到了通用目录。如果你的客户端不读这里，')
        say('请把上面的 nycatai 文件夹复制到它的 Skill 目录，或用 --dir 指定目录重装。')
    say()
    say('下一步：新开一个会话（有的客户端要重启），对 AI 说“用纽猫画一只橘猫”。')
    say('还没有纽猫密钥时，AI 会告诉你怎么注册和建密钥。请不要把密钥发到对话里。')
    return 0


if __name__ == '__main__':
    _rc = main()
    if _rc:
        sys.exit(_rc)
