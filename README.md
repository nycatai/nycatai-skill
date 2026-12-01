# 纽猫 NYCATAI 生图 Skill

让你电脑上的 AI 助手用纽猫 NYCATAI 生成图片，图片直接保存到本地。适用于支持 Skill（SKILL.md）、能在本机运行脚本的 AI 客户端。

## 一条命令安装

需要 Python 3.8 或更高版本。在终端里运行（Windows 把 `python3` 换成 `python`）：

```bash
python3 -c "import urllib.request as u;exec(u.urlopen('https://gitee.com/nycatai/nycatai-skill/raw/main/install.py').read())"
```

国外网络可以改用 GitHub 地址：`https://raw.githubusercontent.com/nycatai/nycatai-skill/main/install.py`。

安装脚本会找到你电脑上已装的 AI 客户端，把 Skill 放进它们的 Skill 目录。它不联网、不读写密钥、不改客户端配置。没认出客户端时，会装到通用目录 `~/.agents/skills/`；也可以加 `--dir` 指定目录（先下载 `install.py`，再运行 `python3 install.py --dir <目录>`）。

也可以直接把这句话发给你的 AI 助手，让它替你装：

> 请运行这条命令安装纽猫生图技能（Windows 把 python3 换成 python）：`python3 -c "import urllib.request as u;exec(u.urlopen('https://gitee.com/nycatai/nycatai-skill/raw/main/install.py').read())"`。装好后告诉我下一步。

## 手动安装

把 `skills/nycatai` 文件夹整个复制到你的客户端读取 Skill 的目录（见客户端文档），或者在 Release 页下载安装包，在客户端界面里上传。

## 使用

1. 装好后新开一个会话（有的客户端要重启），对 AI 说“用纽猫画一只橘猫”。
2. 还没有纽猫密钥时，AI 会告诉你步骤：在 [nycatai.com](https://nycatai.com/auth/register) 注册、充值、在「API 密钥」页建一把密钥，然后在你自己的终端里运行 AI 给出的 `login` 命令粘贴密钥。
3. 之后让 AI 生图即可。图片保存在当前目录的 `nycatai-images/`。

生图按张计费，从你的余额里扣，价格见 [生图文档](https://nycatai.com/docs/image)。

## 密钥与隐私

- 密钥只保存在你的电脑上：环境变量 `NYCATAI_API_KEY`，或 `~/.nycatai/config.json`（只有你能读）。脚本不会打印密钥。
- 请不要把密钥发到对话里。建密钥时建议设一个小额度，并只允许生图型号。
- 脚本只访问 `api.nycatai.com` 和返回的图片地址，只用 Python 标准库，没有第三方依赖。

## 目录

| 路径 | 内容 |
|---|---|
| `skills/nycatai/` | Skill 本体：`SKILL.md` 和 `scripts/nycatai.py` |
| `install.py` | 一条命令安装脚本，由 `build.py` 生成，内嵌 Skill 文件 |
| `install.template.py`、`build.py` | 生成 `install.py` 和 Release 安装包 |
| `tests/test_mock.py` | 本机模拟测试，不访问网络：`python -I tests/test_mock.py` |

## 许可证

MIT-0，见 [LICENSE](LICENSE)。
