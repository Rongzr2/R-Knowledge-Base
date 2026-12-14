# R-Knowledge-Base

[feishu-kb](feishu-kb/SKILL.md) 让 Codex 按需查找飞书个人笔记、核对原文并整理复盘。脚本只读。用户明确要求写回时，Codex 可通过飞书 CLI 单独执行更新。

## 在另一台 Windows 电脑上使用

1. 准备 Git、Python 3.10 或更新版本和 [飞书官方 CLI](https://github.com/larksuite/cli)。脚本使用 npm 默认全局安装位置。
2. 用相同的飞书账号在本机配置并授权 `personal-docs`，可以复用已有应用。按标题读取需要个人知识库目录和文档读取权限，搜索需要文档搜索权限。不要把密钥、令牌或登录缓存放进仓库。
3. 在 PowerShell 中执行以下命令。若已安装同名技能，先对比版本，避免覆盖原有配置。

```powershell
git clone https://github.com/Rongzr2/R-Knowledge-Base.git
$skills = Join-Path $HOME '.codex\skills'
$dest = Join-Path $skills 'feishu-kb'
if (Test-Path -LiteralPath $dest) { throw '已存在 feishu-kb，请先比较版本。' }
New-Item -ItemType Directory -Force -Path $skills | Out-Null
Copy-Item -LiteralPath '.\R-Knowledge-Base\feishu-kb' -Destination $dest -Recurse
python -X utf8 "$dest\scripts\read.py" 首页
```

在 Codex 新会话输入 `$feishu-kb 帮我查看当前目标，并附原文链接`。复制安装后，仓库更新不会自动覆盖已安装副本。周复盘和月复盘需要单独配置，建议只在一台设备上启用。

## 目录约定

脚本在「我的文档库」根目录查找「个人知识库｜首页」，再按标题查找其直接子页。子页包括「知识地图」「关于我」「当前目标」「我的能力地图」「正在进行的事情」「个人成长记录」。

没有这套目录时，也可用 `--search` 搜索本人文档或直接传入有权限的飞书文档链接。仓库不包含个人笔记、私有站点地址或固定文档标识。
