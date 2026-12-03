# 纽猫 NYCATAI Skill

让你电脑上的 AI 助手直接用纽猫 NYCATAI **生成图片、生成视频**，成品自动保存到本地。**新用户注册后可以领免费体验额度**，先试再充。

也可以把问题交给纽猫的对话、编程模型回答。适用于支持 Skill（SKILL.md）、能在本机运行脚本的 AI 客户端。

## 新用户免费领额度

1. 到 [纽猫](https://nycatai.com) 注册（邮箱验证码 + 人机验证）。
2. 登录后打开「兑换与购买」页的 [新人福利](https://nycatai.com/redeem#activity)，按页面提示领取。
3. 领到后打开礼包，额度直接进你的账户，装好本 Skill 就能让 AI 帮你生图、生视频。

新人福利限新账户，领取方式和有效期以页面为准。

## 让 AI 助手替你装

把这段话发给你的 AI 助手：

> 请帮我安装“纽猫 NYCATAI”技能，项目地址 https://github.com/nycatai/nycatai-skill 。按项目说明装好后，运行一次检查；如果我还没有纽猫密钥，就告诉我注册和建密钥的步骤，并提醒我领新人免费额度。不要让我把密钥发到对话里。

## 一条命令安装

需要 Python 3.8 或更高版本。在终端里运行（Windows 把 `python3` 换成 `python`）：

```bash
python3 -c "import urllib.request as u;exec(u.urlopen('https://raw.githubusercontent.com/nycatai/nycatai-skill/main/install.py').read())"
```

安装脚本会找到你电脑上已装的 AI 客户端，把 Skill 放进它们的 Skill 目录。它不联网、不读写密钥、不改客户端配置。没认出客户端时，会装到通用目录 `~/.agents/skills/`；也可以加 `--dir` 指定目录（先下载 `install.py`，再运行 `python3 install.py --dir <目录>`）。

## 手动安装

把 `skills/nycatai` 文件夹整个复制到你的客户端读取 Skill 的目录（见客户端文档），或者在 Release 页下载安装包，在客户端界面里上传。

## 使用

1. 装好后新开一个会话（有的客户端要重启），对 AI 说“用纽猫画一只橘猫”或“用纽猫做一段橘猫散步的视频”。
2. 还没有纽猫密钥时，AI 会帮你打开纽猫登录页，并弹出一个终端窗口：
   - 在浏览器里登录（没有账户就点注册），登录后会到「API 密钥」页，点密钥右边的复制按钮；
   - 回到弹出的窗口粘贴，按回车。输入的内容不会显示。
3. 之后直接对 AI 说要做什么：
   - 生图：“用纽猫画一张竖版海报”。图片保存在当前目录的 `nycatai-images/`。
   - 图生图：“用纽猫把这张图的背景换成雪山”，或给一张角色参考图让它照着出图。参考图可以是本地图片或 https 链接。
   - 生视频：“用纽猫做一段 5 秒的视频：雨中散步的橘猫”。AI 会先告诉你预计扣费，你同意后才提交；视频一般要几分钟，保存在 `nycatai-videos/`。
   - 对话、编程模型：“用纽猫的编程分组帮我审一下这个文件”。AI 会把问题和你同意附带的文件发给纽猫的模型，再把回答转给你。
   - 不知道有哪些模型、多少钱：“纽猫有哪些分组和模型”。

生图、视频、对话都从你的账户余额扣费（新人福利领到的额度也能用），价格见 [模型广场](https://nycatai.com/models)。余额不足时，到「兑换与购买」兑换活动兑换码或充值。想在命令行编程助手、IDE 插件里直接用纽猫的模型，请用 [编程文档](https://nycatai.com/docs/coding) 里的「一键接入」。

## 密钥与隐私

- 密钥只保存在你的电脑上：环境变量 `NYCATAI_API_KEY`，或 `~/.nycatai/config.json`（只有你能读）。脚本不会打印密钥。
- 请不要把密钥发到对话里。建密钥时建议设一个小额度；如果给密钥限制了型号，要用的生图、视频、对话型号都要勾上。
- 让 AI 用对话模型时，问题和你同意附带的文件会发给纽猫；脚本会拒绝看起来是密钥、凭据的文件（如 `.env`、私钥）。生视频时用的本地参考图会上传到纽猫素材库。
- 脚本只访问 `api.nycatai.com` 和返回的图片、视频下载地址，只用 Python 标准库，没有第三方依赖。

## 目录

| 路径 | 内容 |
|---|---|
| `skills/nycatai/` | Skill 本体：`SKILL.md` 和 `scripts/nycatai.py` |
| `install.py` | 一条命令安装脚本，由 `build.py` 生成，内嵌 Skill 文件 |
| `install.template.py`、`build.py` | 生成 `install.py` 和 Release 安装包 |
| `tests/test_mock.py` | 本机模拟测试，不访问网络：`python -I tests/test_mock.py` |

## 许可证

MIT-0，见 [LICENSE](LICENSE)。
