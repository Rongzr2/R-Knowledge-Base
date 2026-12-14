# R-Knowledge-Base

[feishu-kb](feishu-kb/SKILL.md) 支持飞书原文读取、本地段落检索和知识地图维护。查询默认只读，地图更新有独立的写入开关。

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

## 启用本机语义检索

在建库用户的 PowerShell 中执行。建议使用 64 位 Python 3.10 或 3.11。安装脚本下载固定版本的 [BGE 中文模型](https://huggingface.co/Xenova/bge-small-zh-v1.5) 和分词表，并校验文件。向量由本机 CPU 计算。查询时，匹配片段会返回当前 Codex 对话。

```powershell
$scripts = Join-Path $HOME '.codex\skills\feishu-kb\scripts'
& "$scripts\setup.ps1"
python -B -X utf8 "$scripts\kb.py" sync
python -B -X utf8 "$scripts\kb.py" search '我以前是怎么解决产品定位不稳定的'
python -B -X utf8 "$scripts\kb.py" recent --limit 5
python -B -X utf8 "$scripts\kb.py" status
```

同步按本人拥有的文档分页读取，通过标题、地址与更新时间识别变化。普通云文档按标题层次和日期分段，长段重叠切分。没有可解析正文的页面、表格和附件仅按标题检索。图片内文字未做 OCR。首页和知识地图不作为检索来源，避免循环引用。首次同步耗时较长。若个别正文无法读取，保留上次完整快照，恢复权限后重新同步。

`recent` 展示各章节提取的候选原句和另一份资料中的相关片段。新内容优先，改写或删除的旧摘录会在同步时移除。相似度只代表线索。正文、向量、来源地址和摘录在 `%LOCALAPPDATA%\feishu-kb` 下用 Windows DPAPI 加密，只有建库的本机用户能正常读取。换电脑请在新设备重新建索引；切换或退出飞书账号不会清除本地缓存。

## 自动维护与核验

运行 `python -B -X utf8 "$scripts\kb.py" sync --publish` 会同步并更新私人知识地图的自动区域。只写统计、资料链接和关联建议，不复制日记原句。原始手工目录保留，后续新增链接显示在自动区。脚本按版本更新单块，内容一致则跳过，手改自动区会触发冲突保护。需要长期保存的内容写在自动区外。

定时维护由本机 Codex 计划任务调用上述命令。安装技能不会创建计划任务。建议只选一台设备负责发布，其余设备执行不带 `--publish` 的同步。定时执行依赖设备、登录和权限。周复盘、月复盘与地图维护相互独立。

在仓库根目录运行 `python -B -X utf8 -m unittest discover -s feishu-kb/tests -v` 验证增量处理和地图保护，测试使用模拟资料。

## 目录约定

脚本在「我的文档库」根目录查找「个人知识库｜首页」，再按标题查找其直接子页。子页包括「知识地图」「关于我」「当前目标」「我的能力地图」「正在进行的事情」「个人成长记录」。

没有这套目录时，也可用 `--search` 搜索本人文档或直接传入有权限的飞书文档链接。仓库不包含个人笔记、私有站点地址或固定文档标识。
