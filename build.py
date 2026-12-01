#!/usr/bin/env python3
"""生成安装脚本和安装包。

用法：python -I build.py [--install-url <install.py 的对外地址>]

产物：
  install.py                         仓库根目录，内嵌 Skill 文件的一条命令安装脚本（要提交）
  dist/nycatai-skill-<版本>.zip      给只能在界面里上传 Skill 的客户端用（发布到 Release，不提交）

版本号取自 skills/nycatai/scripts/nycatai.py 的 VERSION。改了 Skill 文件后要重新运行本脚本并提交 install.py。
"""

import argparse
import base64
import hashlib
import pathlib
import pprint
import re
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
SKILL = ROOT / 'skills' / 'nycatai'
DIST = ROOT / 'dist'
DEFAULT_INSTALL_URL = 'https://raw.githubusercontent.com/nycatai/nycatai-skill/main/install.py'
# 固定时间戳：内容不变时安装包的校验值不变
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def skill_files():
    return sorted(f for f in SKILL.rglob('*') if f.is_file() and '__pycache__' not in f.parts)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--install-url', default=DEFAULT_INSTALL_URL, help='install.py 的对外地址，写进安装脚本的注释')
    args = p.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')

    src = (SKILL / 'scripts' / 'nycatai.py').read_text(encoding='utf-8')
    version = re.search(r"^VERSION = '([^']+)'", src, re.M).group(1)
    files = skill_files()

    embedded = {f.relative_to(SKILL).as_posix(): base64.b64encode(f.read_bytes()).decode('ascii') for f in files}
    tpl = (ROOT / 'install.template.py').read_text(encoding='utf-8')
    install = (tpl.replace('__VERSION__', version)
               .replace('__INSTALL_URL__', args.install_url)
               .replace('__FILES__', pprint.pformat(embedded, width=120)))
    (ROOT / 'install.py').write_bytes(install.encode('utf-8'))

    DIST.mkdir(exist_ok=True)
    zip_path = DIST / f'nycatai-skill-{version}.zip'
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in files:
            info = zipfile.ZipInfo('nycatai/' + f.relative_to(SKILL).as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if f.suffix == '.py' else 0o644) << 16
            z.writestr(info, f.read_bytes())

    print(f'版本 {version}，{len(files)} 个 Skill 文件')
    print(f'install.py  SHA-256 {hashlib.sha256((ROOT / "install.py").read_bytes()).hexdigest()}')
    print(f'{zip_path.name}  SHA-256 {hashlib.sha256(zip_path.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
