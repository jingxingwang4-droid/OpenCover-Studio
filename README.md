# OpenCover Studio

OpenCover Studio 是一款在 Windows 上本地运行的翻唱工具。桌面版提供原词换声、改词重唱、音色管理和试听、音色训练、任务记录与组件管理。工作台显示最近完成的翻唱和推荐音色，可以直接试听。

- 想保留原词和原伴奏，可以进入“原词翻唱”，选择 RVC 或 DDSP 音色。
- 想换掉歌词，可以进入“改词翻唱”，把新旧歌词放在左右两栏，点“下一处修改”逐行检查差异。

“改词翻唱 Beta”固定由 YuE2 全曲重唱。上传完整原曲，填入逐行对应的原歌词和完整新歌词，就能生成。即使只改一个字，所有句子都会一起重唱，伴奏也会重新编配。只想给原唱换音色时，请使用“原词翻唱”。

整段成品按原唱的进唱和收尾自动校时，导出长度与输入一致。每个字的咬字时刻可能略有变化。词谱和分轨由软件生成，UVR5 或 YuE2 不可用时直接报错。详见[改词翻唱工作流](docs/LYRIC_WORKFLOW.md)。

## 本地开发运行

要求 Windows 10/11 与 Python 3.10 或 3.11：

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python app.py
```

## 本机桌面版

双击项目根目录的 `OpenCoverStudio.exe`，与同目录的 `OpenCoverStudioWorker.exe`、`_opencover_runtime` 和现有后端资源配合使用。开发时也可双击 `app.py`，启动器会自动切换到项目的 `pythonw.exe`。界面先显示，显卡与 CUDA 检测在后台进行。

关闭本机桌面程序后，可运行 `.venv\Scripts\python.exe scripts\build_local_app.py` 更新本机安装。安装前会在独立目录绘制全部页面，调用打包后的工作进程实际导出并核对 WAV，同时检查构建期间源码是否发生变化。旧版程序与运行库保存在 `workspace/source_backups/local_app_*`。本机入口依赖当前项目资源，迁移前请阅读下方的构建说明。

程序不会打开浏览器，也不会启动 Web 服务。GUI 推理任务由 `QProcess` 启动独立 worker，第三方后端仅通过参数列表调用，禁止 `shell=True`。

## 使用流程

1. 在“组件管理”确认 FFmpeg、分离组件以及 RVC 或 DDSP 已经安装且通过真实 smoke test。
2. 在“音色管理”或“原词翻唱”点击“导入音色”。RVC 接受 `.pth/.pt` 和可选 `.index`；DDSP 接受 `.pt/.ckpt` 和配套 `.yaml/.yml`，导入后统一保存为上游要求的 `config.yaml`。
3. 试听可明确选择“自动生成 / 上传 / 暂不生成”。上传支持 WAV/FLAC/MP3/M4A，经 FFmpeg 限长并统一为 `preview.wav`；自动模式优先用本机《惊鹊》第一句干声（存在时），否则回退到 CC0 标准干声，并始终通过目标模型真实推理。
4. 拖入歌曲，选择 RVC 或 DDSP 音色并点击“开始翻唱”。分离、改词生成和音色转换分别缓存；换混音或格式可复用已校验的推理结果。
5. 在改词页填写或导入新旧歌词 TXT/LRC，也可先自动识别再校对。两份歌词行数要一致，新歌词中也要保留未改的句子。点击“开始改词翻唱”后，软件自动完成转谱、全曲重唱、校时和导出。
6. 在“任务记录”里点“原曲”或“翻唱”，可以在相同播放位置对比。点“导出音频”从任务的无损混音导出 WAV、FLAC 或 MP3。仅当原混音已不在时才使用现有的成品。
7. 想保留演唱和编配、换个声音，选“更换音色生成”。想换一种唱法，选中已完成的改词任务点“再唱一版”。上一版和新一版各有一条记录。

任务依次执行，待处理任务也可以取消。可从任务记录的更多菜单导出日志包。应用异常退出后，再次启动会把遗留的排队或运行中任务标记为失败，允许重新提交。清理缓存会保留音色、运行环境、历史记录和导出文件，随后再次生成可能需要重新推理。

原词翻唱的 RVC 转换若捕获到明确的 CUDA OOM，会等待失败的后端子进程退出并释放 CUDA 上下文，再按显存模式使用 8～45 秒分段有限重试；次数有限，仍失败时任务记录显示 `CUDA_OOM`，不会无限循环。改词任务选择 RVC 时统一转换人声，原生歌声无需音色转换。

`assets/preview_sources/jingque_first_line.wav` 是从用户本机《惊鹊》测试曲的真实分离主唱中截取的 5.52 秒片段，只用于本机音色试听，不进入 Git 或公开发行包。没有该本机片段时，程序使用 owstu 在 Freesound 发布的 9.008 秒 CC0 清唱素材 `neutral_melody.wav`。两种源音频都只能作为模型输入，不会直接冒充转换结果。当前本机的丰川祥子 RVC 模型来源和再分发许可未知，因此被 `.gitignore` 排除，也不会打入公开发行包。资源状态详见 `config/resource_manifest.yaml`。

“音色管理”按本机清单显示音色，支持按名称、简介、语言搜索，按推荐、名称或最近使用排序。转换时只列出可用音色。社区角色模型的训练数据或再分发权利仍需核验，不随公开发行包分发。

工作台横幅使用 `assets/背景1.*` 等本机素材，模型头像缺失时使用文字占位。左上角和窗口优先使用 `assets/品牌图标.jpg`，缺失时回退到 `assets/图标.jpg`。图片来源与音色权重的授权情况需分别核对。

## 构建

```powershell
./scripts/build_windows.ps1 Modern
./scripts/build_windows.ps1 Legacy
```

构建脚本生成 windowed GUI 和独立 `OpenCoverStudioWorker.exe`。Qt 以 `CREATE_NO_WINDOW` 启动 worker，因此没有可见终端，同时保留 UTF-8 JSON Lines 进度、SQLite 状态和进程树取消。公开 Modern/Legacy 阶段包含 GUI、worker、顶层 assets/config、FFmpeg 与 CC0 试听源；受限制权重不进入公开包。

公开构建不会递归复制本机 `weights/`，因此白菜、祥子和其他本机模型不会意外进入公开包。

### v0.3 个人迁移包

简洁版提供原词翻唱、音色管理和训练。完整版增加 YuE2 全曲改词、歌词识别与对齐。两个版本都从根目录启动，解压到不同的短路径即可。使用前请阅读[个人迁移说明](docs/LOCAL_ONLY_FULL_PACKAGE.txt)。

在已配置全部本机资源的 Windows 开发环境中，先运行 `scripts/build_local_app.py` 生成桌面版。确保 `7z` 在 PATH 中或设置 `OPENCOVER_7Z` 指向 7-Zip 可执行文件。清理或移走上次临时组装目录 `workspace/release_03/payload`，另存已有的同名 ZIP。依次执行以下步骤。构建器会按版本检查界面、后台导出、独立 Python 环境和 GPU，再校验 ZIP 完整性。

```powershell
foreach ($step in 'common','extra','yue','lite','full') {
    .venv\Scripts\python.exe scripts/build_private.py $step
    if ($LASTEXITCODE -ne 0) { throw "组装失败 $step" }
}
```

本地 ZIP 写入 `release/_private`，校验记录写入 `workspace/release_03`。迁移包包括本机导入的音色和受限制的第三方资源，仅供本人使用。公开仓库只提供代码和项目资源，不包含这些模型。DDSP 资源可以用 `./scripts/restore_ddsp_resources.ps1 -Install` 按固定来源和 SHA-256 恢复。

源码环境可运行 `./scripts/install_alignment.ps1` 安装固定版本的对齐扩展；脚本使用独立 Python 3.10 环境、核验官方 Whisper 模型 SHA256，并且只有真实 CUDA 强制对齐 smoke 通过后才写入可用 marker。Stable-ts 上游已于 2026-05-30 归档，此维护风险会保留在组件说明中。

## 安全与版权

- 原创代码采用 MIT；Qt/PySide6、FFmpeg、后端、模型、权重、音频和图片各自遵守其许可证。
- 模型导入计算 SHA256、拒绝重复和覆盖，不执行模型目录中的脚本。
- 组件页现可从核验清单启动独立下载 worker，支持断点、自动重试、速度/进度、取消、缓存复用、大小与 SHA256 校验。安装器拒绝 HTML 冒充文件、路径穿越、符号链接、异常压缩比、越界和覆盖已有文件；下载成功不等于后端可用，界面仍以真实 smoke test 为准。
- 请仅使用得到授权的歌曲、模型、角色素材和训练数据。

## 开发致谢

OpenCover Studio 的需求整理、实现、测试、打包与仓库维护过程中使用了 [OpenAI Codex](https://developers.openai.com/codex/) 作为开发辅助工具。项目决策、发布与责任归项目所有者。
