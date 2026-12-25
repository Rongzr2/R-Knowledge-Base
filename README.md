# R-Knowledge-Base

[feishu-kb](feishu-kb/SKILL.md) 支持从当前对话保存飞书笔记、查找历史经验、补充证据和复盘。默认关闭历史采集、自动入库和地图发布。

## V2.0 日常使用

安装并初始化后，在新的 Codex 会话中可以直接说以下几句话。需要明确选用技能时，在开头加 `$feishu-kb`。

- 「把刚才的排查过程记到飞书知识库，只记方法。」写入后返回原文链接。
- 「把这句话按原话存入飞书知识库。」保留指定摘句，不替用户重写。
- 「补到上次的九点标定方向排查里，今天只测了 X 轴。」按日期追加证据，保留此前判断。
- 「这次对话不要记录。」清除对应的未发布候选，并在本机排除此会话。已保存的飞书原文不删除。

技能参与会话时，可以对有复用价值的经验推荐一次记录。回复“保存”“只记方法”或“跳过”即可。没有全局会话结束钩子，未加载技能的对话不能保证出现推荐。“保存项目进度”继续写项目自己的记录。具体处理步骤见[当前对话入库](feishu-kb/SKILL.md#当前对话入库)。

### 本地预演

在仓库根目录运行以下命令。预演用临时目录模拟会话和项目清单，不访问私人对话、索引或飞书。

```powershell
python -B -X utf8 .\feishu-kb\scripts\capture.py demo
python -B -X utf8 -m unittest discover -s feishu-kb/tests -v
```

[虚构样例](feishu-kb/examples.json)首轮有 1 条符合模拟自动规则、2 条待确认、4 条跳过。次日的 X 轴更正单列待确认，原样复跑没有新增。单元测试只用模拟资料，换说法检索测试使用已安装的本地模型。另有联网脚本 `feishu-kb/tests/acceptance.py`，默认只检查私人验收页。仅在获得授权时加 `--write-test-page`，将在私人首页下创建或复用一张标明虚构的验收页，追加两条固定样例并回读。

如同时获准更新本机加密索引，加 `--verify-search` 会运行不带地图发布的同步，并在新 Python 进程中换个说法检索原链接、日期和后续实测。仅使用该参数时不会创建或写入验收页。Windows 沙箱无法使用登录或用户加密时需要在建库用户环境执行，不能退回明文缓存。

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
python -B -X utf8 "$dest\scripts\capture.py" init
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

对本机已登记所属私人目录的系列笔记，若飞书搜索漏列，`sync` 会从原目录补查已登记的文档。只补同一私人库、同一父目录下仍存在的原始文档，不跟随快捷方式。补查依赖本机加密的入库记录，换电脑后不会随技能代码迁移。

`recent` 展示各章节提取的候选原句和另一份资料中的相关片段。新内容优先，改写或删除的旧摘录会在同步时移除。相似度只代表线索。正文、向量、来源地址和摘录在 `%LOCALAPPDATA%\feishu-kb` 下用 Windows DPAPI 加密，只有建库的本机用户能正常读取。换电脑请在新设备重新建索引；切换或退出飞书账号不会清除本地缓存。

## 自动维护与核验

运行 `python -B -X utf8 "$scripts\kb.py" sync --publish` 会同步并更新私人知识地图的自动区域。只写统计、资料链接和关联建议，不复制日记原句。原始手工目录保留，后续新增链接显示在自动区。脚本按版本更新单块，内容一致则跳过，手改自动区会触发冲突保护。需要长期保存的内容写在自动区外。

定时维护由本机 Codex 计划任务调用上述命令。安装技能不会创建计划任务。建议只选一台设备负责发布，其余设备执行不带 `--publish` 的同步。定时执行依赖设备、登录和权限。周复盘、月复盘与地图维护相互独立。

## 采集范围和日常维护

`init` 只在文件不存在时复制[默认规则](feishu-kb/rules.example.json)。日常只编辑 `%LOCALAPPDATA%\feishu-kb\capture\rules.json`。该文件在仓库外，以明文保存授权范围，不要填入凭据。候选摘要、处理进度、拒绝记录和链接保存在同目录下由 Windows 当前用户加密的 `state.dat`，不另存完整对话。状态仅在本机生效。

| 规则 | 含义 |
| --- | --- |
| projects、since | 完整项目路径数组及北京时间起始日期 YYYY-MM-DD。项目为空时不查会话库，路径不包含子目录 |
| exclude_sessions、exclude_words | 排除的会话 ID 和禁采词。项目标识、内部专名应提前排除 |
| targets | 分类到私人库标题路径的映射，优先选择其下唯一同名专题，找不到时追加到指定页。目录重名、快捷方式或版本异常时停止 |
| auto | 默认空数组。仅支持“技术”“创作”中带用户实测依据和方法的候选。判断依靠本机文本规则，可能漏掉敏感内容或误识别验证状态，应先检查预演结果 |
| publish_map | 默认 false。写后同步本机索引，只有单独授权并打开此开关才连带发布地图 |

以下命令中的 `$cap` 指向安装版 `capture.py`。先获得项目、日期、排除范围及自动类别授权，再使用历史功能。授权的预演会推进本机进度并保留待确认摘要，后续仍能处理已有候选。

```powershell
$cap = Join-Path $HOME '.codex\skills\feishu-kb\scripts\capture.py'
python -B -X utf8 $cap pending
python -B -X utf8 $cap review 2026-12-01 2026-12-31
```

- `pending <编号>` 查看一条，`choose <编号> 保存`、`choose <编号> 只记方法` 或 `choose <编号> 跳过` 处理指定候选。仅在候选仍存在时复用编号。写入状态不明时先回读，版本变化或人工修改须人工核对。已保存但索引失败，用 `retry-sync` 补同步。
- `daily` 依赖本机 Codex 的会话目录数据库和带 final_answer 标记的消息。只读取获准项目的非归档会话，跳过当前执行会话，按完整轮次保留位置，无需逐天补跑。日志格式或数据库结构变化时需复核。自动化任务、内部指令、工具输出和图片不作为笔记来源。
- `daily --write` 会处理符合规则的自动队列，包含预演积累的候选。只在单独授权后把该命令配置成一台机器上的每日任务。暂停任务并清空 projects 和 auto 即停止后续采集和自动写入。安装不创建任务。
- `review` 按日期范围合并同一分类和标题的记录，以最新原文为准。更名或跨分类的同一事件需在复盘时核对来源。历史采集使用规则提取，当前对话由 Codex 整理，两者使用相同的来源及正文去重。

## 目录约定

脚本在「我的文档库」根目录查找「个人知识库｜首页」，再按标题查找其直接子页。子页包括「知识地图」「关于我」「当前目标」「我的能力地图」「正在进行的事情」「个人成长记录」。

没有这套目录时，也可用 `--search` 搜索本人文档或直接传入有权限的飞书文档链接。仓库不包含个人笔记、私有站点地址或固定文档标识。
