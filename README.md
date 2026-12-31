<div align="center">
  <img src="packaging/app-icon.png" width="76" height="76" alt="声笺应用图标">
</div>

<h1 align="center">声笺</h1>

<p align="center"><strong>Windows 本地 AI 配音工作台</strong></p>

<p align="center">
  <a href="https://github.com/shuming-lsz/index-tts-studio/releases/download/v1.0/Shengjian-Lite-Setup-1.0.exe"><strong>下载声笺 1.0</strong></a>
  · <a href="https://github.com/shuming-lsz/index-tts-studio/releases/tag/v1.0">发布说明</a>
  · <a href="https://github.com/shuming-lsz/index-tts-studio/releases/download/v1.0/SHA256SUMS.txt">SHA-256 校验文件</a>
</p>

<p align="center">Windows 10 / 11 x64 · 轻量安装包约 104 MiB · 模型按需下载</p>

声笺基于 IndexTTS 开发。上传一段参考录音就能合成一条台词，也可以导入多角色剧本或字幕，在同一个工作台完成生成、补录、审听和交付。合成在本机运行，音色档案、任务记录和成品保存在本机。

[安装与首次启动](#安装与首次启动) · [配音工作流](#配音工作流) · [模型与音色](#模型与音色) · [本地 API](#本地-api) · [文档与反馈](#文档与反馈)

![声笺 1.0 的生成语音工作台，左侧编辑合成文本和参数，右侧选择参考音色并试听成品](docs/studio/images/workbench-1.0.png)

## 安装与首次启动

建议为运行依赖和模型预留约 20 GB 磁盘空间。IndexTTS 2.5 已在 RTX 4060 Laptop 8 GB 上验证，可自动进入低显存模式。其他模型和硬件组合的资源需求会有差异。

1. 运行 `Shengjian-Lite-Setup-1.0.exe`，安装后从开始菜单打开「声笺轻量版」。
2. 首次启动时确认联网准备依赖。界面使用 Microsoft Edge WebView2。若缺少 Microsoft Visual C++ x64 运行库，启动器会提供官方下载入口。
3. 缺少可用模型时，软件会打开「模型管理」。首次使用可下载 **IndexTTS 2.5**。下载完成后点「设为下次启动模型」，重新打开声笺。
4. 在「生成语音」中上传一段 **5–15 秒、单人、无伴奏**的参考录音，输入台词并选好语言，点击「生成语音」。也可以先用工作台的「试用示例」。

安装包采用圆环科技部自签名证书，Windows 可能提示发布者不受信任。需要核对下载时，在 PowerShell 运行以下命令，将结果与发布页的校验文件比对。

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\Shengjian-Lite-Setup-1.0.exe
```

已装 **0.1.5 轻量版**可在原目录升级。默认安装路径是 `%LOCALAPPDATA%\Programs\Shengjian-Lite`。升级及卸载会保留该目录下的 `data`，其中有模型、设置、音色档案及默认输出。自定义输出目录的位置可在「输出设置」查看。[安装与排障说明](docs/studio/使用说明.md#windows-轻量版)

## 配音工作流

### 单句与音色档案

用参考录音保留说话人的音色，用文本、语言和时长系数控制台词。IndexTTS 支持跟随参考的情感、使用另一段情感参考音频，或设置八维情感向量。把常用参考录音和生成参数存为「音色档案」，下次可直接选用。

成品可试听并导出为 **WAV / MP3 / FLAC**。输出时可选峰值归一化和裁剪首尾静音。在生成历史里可按项目、角色或台词检索，使用原设置重生成，也能并排试听多个版本。

### 多角色剧本与定稿

1. 为每个角色准备一个音色档案，在「批量生成」中导入包含编号、角色和台词的 CSV。单角色项目也可以直接粘贴台词，每行一句。
2. 需要改稿时，用同一批次按台词编号更新脚本。未改动的台词可保留已有成品。项目读法词表、单句参数及暂停后继续，适合只补录需要调整的台词。
3. 按脚本顺序连续审听，标记待补录项，为每句选择定稿。完成后导出包含音频、已有或补生成的字幕及交付清单的 ZIP。

### 按字幕时间轴配音

用 SRT 创建批次，声笺保留每句的起止时间。生成后可导出按原时间轴放置语音的**整轨 WAV**和配套 SRT。超出字幕时段的台词会列出编号，便于逐句调整。已有录音也可以用 Whisper 生成字幕或将原稿与音频对齐。[批量生成操作手册](docs/studio/技术手册.md#8-批量生成)

## 模型与音色

| 想做的事 | 在「模型管理」中选择 |
| --- | --- |
| 用参考声音配音，并做细致的情感控制 | **IndexTTS 2.5**。支持中文、英语、日语、西班牙语和阿拉伯语 |
| 使用已有 IndexTTS 2 配置 | **IndexTTS 2** |
| 用参考录音进行多语言克隆 | **Qwen3-TTS 0.6B Base**。可提供参考录音的逐字稿 |
| 用内置音色快速生成英语语音 | **Kokoro-82M** |
| 用文字描述新声线，先试听再入档 | **Qwen3-TTS 1.7B VoiceDesign** 或 **VoxCPM2**。VoxCPM2 也可结合参考音频 |

模型下载支持进度查看、暂停和续传。音色定制模型可与主模型分别配置，按硬件评估结果选择按需加载或同时常驻。可用语言和参数取决于当前模型，以工作台或 `/api/v1/health` 的显示为准。[模型管理与音色定制说明](docs/studio/技术手册.md#模型管理)

## 本地 API

桌面窗口启动后即可调用。轻量版默认监听 `127.0.0.1:7870`，从源码启动默认使用 `7860`。首选端口被占用时会自动改用可用端口，以实际启动地址为准。

| 操作 | 接口 |
| --- | --- |
| 查看模型和可用语言 | `GET /api/v1/health` |
| 合成并直接取得音频 | `POST /api/v1/tts` |
| 提交长文本或批量任务，随后查询、取消或取回音频 | `POST /api/v1/jobs`，使用返回的任务 ID |
| 从音频生成 SRT 字幕 | `POST /api/v1/subtitles` |
| 查看接口字段及管理 API Key | 工作台的「API 文档」与「API 管理」 |

下面以运行中的 **IndexTTS 2.5 轻量版**为例。将 `reference.wav` 换成有权使用的参考录音文件名。已启用 API Key 时，在请求头中提供 `X-API-Key`。

```powershell
curl.exe --fail "http://127.0.0.1:7870/api/v1/tts" `
  --form-string "text=你好，这是在本地生成的一句配音。" `
  --form-string "lang=ZH" --form-string "emotion_mode=same" `
  --form "prompt_audio=@reference.wav" --output "take.wav"
```

[完整 REST API 与批量命令示例](docs/studio/接口文档.md)

## 文档与反馈

工作台顶部的「技术手册」可离线打开，左侧目录支持跳转，页面也可搜索。

![声笺 1.0 内置技术手册，左侧目录可跳转操作章节](docs/studio/images/manual-1.0.png)

| 入口 | 适合查阅的内容 |
| --- | --- |
| [使用说明](docs/studio/使用说明.md) | 安装、启动、输出位置和数据目录 |
| [技术手册](docs/studio/技术手册.md) | 界面操作、配音参数、批次交付和排障 |
| [接口文档](docs/studio/接口文档.md) | 请求参数、异步任务、鉴权和字幕 |
| [开发说明](docs/studio/DEVELOPMENT.md) | 源码结构、测试、Windows 构建 |
| [交付状态](docs/studio/CURRENT.md) · [验收指南](docs/studio/CLEAN_MACHINE_ACCEPTANCE.md) | 已验证的环境、已知局限和复现步骤 |

<details>
<summary>从源码运行</summary>

在纯英文路径下使用 uv 拉取 Python 依赖。进入源码目录后启动工作台。

```powershell
git clone https://github.com/shuming-lsz/index-tts-studio.git
cd index-tts-studio
uv run --extra webui webui.py
```

源码版也可在「模型管理」中下载模型。测试与打包步骤见 [开发说明](docs/studio/DEVELOPMENT.md)。

</details>

使用中遇到问题，可提交 [GitHub Issue](https://github.com/shuming-lsz/index-tts-studio/issues/new)，附上声笺版本、Windows 版本、模型名称、复现步骤和相关报错。原名 **IndexTTS Studio** 的旧版仍可在 [历史便携版说明](docs/studio/0.1.5便携版说明.md) 和 [Release 归档](https://github.com/shuming-lsz/index-tts-studio/releases) 中找到。

## 上游与许可

声笺基于 [IndexTTS](https://github.com/index-tts/index-tts) 开发。声笺对原模型所作的改动与原模型权利人无关，原权利人不为本项目背书、担保或承担责任。

IndexTTS 的原始许可与免责声明见 [中文许可](LICENSE_ZH.txt)、[英文许可](LICENSE) 和 [免责声明](DISCLAIMER)。其他模型的许可见各自的模型说明。请使用有权使用的参考录音。[许可与声音授权说明](docs/studio/LICENSE_AND_VOICE_NOTES.md)
