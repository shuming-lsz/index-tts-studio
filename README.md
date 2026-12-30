<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/indextts_icon_dark.png"/>
  <img src="assets/indextts_icon_light.png" width="300" alt="IndexTTS Studio"/>
</picture>

# IndexTTS Studio 0.1.5

**把 IndexTTS 2.5 变成可日用的本地 Windows 声音工作台。**

[![Version](https://img.shields.io/badge/version-0.1.5-6f42c1?style=flat-square)](https://github.com/shuming-lsz/index-tts-studio/releases/tag/v0.1.5-studio)
[![Platform](https://img.shields.io/badge/Windows%2010%2F11-x64-0078D4?style=flat-square&logo=windows&logoColor=white)](#系统要求)
[![GPU](https://img.shields.io/badge/NVIDIA-CUDA-76B900?style=flat-square&logo=nvidia&logoColor=white)](#系统要求)
[![Tests](https://img.shields.io/badge/tests-151%20passed%20%7C%202%20skipped-2ea043?style=flat-square)](#质量与验证)
[![Model License](https://img.shields.io/badge/model%20license-bilibili-lightgrey?style=flat-square)](#许可与声音)

[功能一览](#功能一览) · [主界面](#主界面) · [下载与运行](#下载与运行) · [REST API](#rest-api-与自动化) · [文档地图](#文档地图)

</div>

> [!IMPORTANT]
> 这是基于 [IndexTTS 2.5](https://github.com/index-tts/index-tts) 的社区分支。本页对应 IndexTTS Studio 0.1.5 便携版。

IndexTTS Studio 把零样本声音克隆、多情感控制、音色档案和本地 REST API 放进一个 Windows 桌面应用。**模型、Python 运行时、依赖和原生启动器都在包里**：解压后即可在本机使用，不需要把文本或参考音色发送到云端。

## 主界面

<p align="center">
  <img src="docs/studio/images/studio-main.png" width="900" alt="IndexTTS Studio 主界面：参考音色、合成文本、生成结果、情感控制和输出设置">
</p>
<p align="center"><sub>主界面：左边选参考音色、输入台词，右边试听、下载和复用参数。</sub></p>

## 功能一览

### 生成语音

![生成语音图例：参考音色 → 文本 + 语言 → 情感 + 参数 → 试听 / 下载](docs/studio/images/guide-01-generate.png)

- **零样本声音克隆**：给一段 5–15 秒的干净单人声音就能用，不需要训练模型。支持 **中文、英语、日语、西班牙语、阿拉伯语**。
- **参考音色**：拖拽上传或录制；同一说话人可上传多段素材，系统做启发式质量评分并预选推荐素材。
- **合成文本**：直接输入台词，支持长文本自动分段；`时长系数` 可在 0.5–2.0 之间调快慢。
- **多种输出方式**：生成后在线试听、下载，可选 **WAV / MP3 / FLAC**，并指定本次输出文件夹。
- **快速示例 / 生成历史**：从「快速示例」下拉选一条即可填入对应参考音色、情感设置、文本和语言；历史记录把最近的台词、语言和时长留在本机，可一键复用。
- **高级生成参数**：`top_p`、`top_k`、`temperature`、`num_beams`、`length_penalty`、`repetition_penalty`、`max_mel_tokens` 等。界面有分组折叠，日常用默认即可。
- **可复现与批量**：高级生成参数里有 `seed`（-1 = 每次随机）；「批量生成（一行一条）」沿用当前参考音色、语言、情感和高级参数逐行合成。
- **可选后期**：输出设置里可勾选「峰值归一化（-1 dBFS）」和「裁剪首尾静音」（−45 dBFS 阈值，留 80ms 余量）；默认关闭，不影响原有输出。
- **输出路径**：成品默认按音色档案存入同名子文件夹。更改输出根目录时，可保留、复制或迁移原有成品，也可选择要处理的角色文件夹。
- **字幕 SRT**：生成结果下方「字幕 SRT（Whisper）」可用本机 Whisper small（CPU）识别当前结果并保存同名 `.srt`；API 是 `POST /api/v1/subtitles`。识别文字可能和原台词有出入。
- **多版本对比试听**：从生成历史里多选 2–6 条结果，按 A–F 编号载入多个播放器，比较不同 seed / 参数。

### 情感控制

![情感控制图例：跟参考相同、情感参考音频、8 维情感向量](docs/studio/images/guide-02-emotion.png)

| 方式 | 说明 |
|---|---|
| 跟参考相同 | 直接沿用参考音色里的说话语气。 |
| 情感参考音频 | 上传另一段带情绪的声音作为情感参考，用 `emo_alpha` 调强度（默认 0.65）。 |
| 情感向量 | 8 个维度：**喜 / 怒 / 哀 / 惧 / 厌恶 / 低落 / 惊喜 / 平静**，每个 0–1，可组合。 |

> **音色提示**：强情感可能推高或压低音高、降低音色相似度。建议从 0.65 及以下试起；跨性别或跨音域时，尽量选同性别、音域相近的情感参考。界面与 API 文档已用五种语言附上这条提示，0.1.4 也不会硬裁你输入的权重。

### 音色档案

![音色档案图例：上传素材 → 试听 / 评分 → 保存档案 → 用于生成](docs/studio/images/guide-03-profiles.png)

- 把当前参考音色 + 生成参数存成命名档案，下次一键载入。
- 每个档案有独立的**素材库**：可放同一人的多段音频，看时长、音质评分和建议，选一段用于生成；不同档案的素材和评分互不干扰。
- 「用于生成」回到主界面；「音色素材库」只为当前选中的档案服务。模型实际只会使用选中的那条参考（最多前 15 秒）。

### 桌面体验与数据

![桌面体验图例：原生窗口、外观与语言、数据留在本机](docs/studio/images/guide-04-desktop.png)

- **原生 Windows 启动器** `IndexTTS 2.5.exe`：加载页、自动打开 WebUI，再次双击激活已有窗口；关闭窗口会停止 WebUI 并释放显存。
- 备用入口 `start-webui.cmd`（控制台 + 默认浏览器）；启动器会自动处理中文路径。
- 主界面有**浅色 / 深色 / 跟随系统**主题和界面语言切换；窄窗口会自动改用上下布局。
- 设置、API Key、音色档案、历史、输出和日志都在本地 `data\`；可用 `INDEXTTS_STUDIO_DATA` 改位置。
- 支持**屏幕录制**启动入口，方便在没有复杂录屏软件时演示生成。

### REST API 与自动化

![REST API 图例：同步 /api/v1/tts 与异步 /api/v1/jobs 流程](docs/studio/images/guide-05-api.png)

服务随桌面窗口启动，默认地址 **http://127.0.0.1:7860/**；主页顶部可直接打开「API 文档」，「API 管理」现在是主界面的第三个标签页（生成语音 / 音色档案 / API 管理）。

| 你想做的事 | 接口 |
|---|---|
| 同步生成一段语音 | `POST /api/v1/tts` → 直接返回 WAV / MP3 / FLAC |
| 提交长任务 / 批量任务 | `POST /api/v1/jobs` → `GET /api/v1/jobs/{id}` 查进度 → `GET /api/v1/jobs/{id}/audio` 取音频 |
| 取消任务 | `POST /api/v1/jobs/{id}/cancel` |
| 健康检查 | `GET /api/v1/health` |
| 浏览管理台 | `http://127.0.0.1:7860/api/v1/admin`：在线试音、调用统计、API Key 管理 |
| 批量文本 | `scripts\batch_tts.py lines.txt --prompt examples\voice_03.wav`（一行一条，适合长列表） |

- API Key 可不启用；启用后支持 `X-API-Key` 或 `Authorization: Bearer`。Key 只保存哈希和掩码，创建时展示一次。
- 默认限制：文本 4000 字符；单个上传 50MB，最多 8 个参考、总上传 100MB；每 Key/IP 每分钟 60 次生成请求；队列最多 8 个。
- 桌面版只监听 `127.0.0.1`，不接受 `--host 0.0.0.0`；管理写接口和生成写接口都会拒绝跨站浏览器请求。生成请求和 WebUI 共用一把锁，避免两个推理抢 8GB 显存。
- 完整字段、示例与错误码：[接口文档](docs/studio/接口文档.md)。

```powershell
curl.exe -X POST "http://127.0.0.1:7860/api/v1/tts" -F "text=你好，这是一段通过 API 生成的语音。" -F "prompt_audio=@D:\IndexTTS-Studio-0.1.5-Portable\examples\voice_03.wav" -F "lang=ZH" -F "emotion_mode=same" -o output.wav
```

### 评测与可追溯性

![评测与可追溯性图例：24 条固定用例 → 自动评分 → 人工盲听 → 修复复验](docs/studio/images/guide-06-quality.png)

- **固定评测集**：24 条、覆盖中/英/日/西/阿，包含数字、人名、短句长句、情绪和跨语种；自动看字/词错误率、说话人相似度、时长、削波、静音、DC 等。
- **人工盲听基线（0.1.2）**：24 条五维总分 **4.27 / 5**；发现并修复了句尾留白问题。
- **句尾安全留白（0.1.3 起）**：24 条复验后尾部静音最低 123.4ms（旧 3.9ms）；相关 4 条人工复听全部通过。
- **强情感 A/B**：最稳档位为 `happy 0.45`、`melancholic 0.60`、`emo_alpha 0.65` 折中；跨性别/跨音域参考的基频牵引仍是已知局限。
- 结果与局限详见 [当前状态](docs/studio/CURRENT.md) 与 [评测记录](evals/quality/)。

## 系统要求

| 项目 | 需要 / 已确认 |
|---|---|
| 系统 | Windows 10 / 11 x64 |
| 显卡 | NVIDIA，8GB 显存已实测（RTX 4060 Laptop 8GB）；自动启用低显存模式 |
| 空间 | 约 20GB 可用；ZIP 约 9.6 GiB，解压约 13.4GB |
| 网络 | 便携包已含 6.76GB 模型与运行时；运行不需要在线下载模型 |
| 依赖 | WebView2 Runtime；包内自带 Python 3.11、ffmpeg 和 CUDA 版 Torch |

## 下载与运行

**当前版本：IndexTTS Studio 0.1.5**

- 百度网盘：[IndexTTS-Studio-0.1.5-Portable-Windows-x64.zip](https://pan.baidu.com/s/1zkHY5mMv6zfCoMaZ78utGQ?pwd=1234) · 提取码 `1234`
- 大小：10,303,131,739 字节（约 9.60 GiB）
- SHA-256：`ed9f7ccca08721e166c4bc90d7f446b8640e42067895c6fe5d0a11d218df4798`
- [启动与 SHA-256 校验方法](docs/studio/0.1.5便携版说明.md)。
- 0.1.4 历史版本的百度网盘链接和校验值见 [0.1.4 便携版说明](docs/studio/0.1.4便携版说明.md)。

### 三步启动

1. 把 ZIP 完整解压到**约 20GB 可用空间的新目录**，例如 `D:\IndexTTS-Studio-0.1.5-Portable`。
2. 首次双击 **`start-portable.cmd`**，它把 `.venv\pyvenv.cfg` 重定位到当前目录并打开窗口；之后也可直接双击 `IndexTTS 2.5.exe`。
3. 等模型加载完成，在 http://127.0.0.1:7860/ 开始生成。端口被占用时会自动选下一个空闲端口。

启动器由圆环科技部本地自签名，Windows 可能提示“未知发布者”。详见 [0.1.5 便携版说明](docs/studio/0.1.5便携版说明.md)。

环境自检：`scripts\env_check.py`；模型校验：`scripts\verify_models.py --hash`。

## 0.1.5 更新

- 「模型管理」支持模型下载、更新、切换与断点续传，可查看下载速度、预计剩余时间和文件路径。
- 「音色定制」支持 VoiceDesign 和 VoxCPM2，可试听、填写负面提示词、存档并带到生成页。
- 双模型硬件评估支持按需加载，资源充足时可启用常驻。
- 成品按角色自动归档，切换输出根目录时可按角色选择复制或迁移。
- 增加内置技术手册、可恢复批次和按原设置重生成。

## 0.1.4 更新

- **随机 seed**：`/api/v1/tts` 和 `/api/v1/jobs` 支持可复现的 seed（-1 为每次随机）。
- **后期处理**：可选的峰值归一化（-1 dBFS）和裁剪首尾静音（-45 dBFS，留 80ms 余量）。
- **字幕 SRT**：`POST /api/v1/subtitles` 与界面「字幕 SRT（Whisper）」，本机 Whisper small（CPU）。
- **原生文件夹选择**：输出设置的默认/本次路径都有「📁 更改」按钮，调出 Windows「请选择输出文件夹」窗口。
- **多版本对比试听**：生成历史可多选 2–6 条，按 A–F 编号载入多个播放器。
- **界面更新**：快速示例/历史改下拉（滚动自动锚定）、输出设置与情感控制浮层、高级参数展平、内嵌 API 管理标签页（原顶部入口移入标签栏），管理台输出设置同步绝对路径和文件夹选择。
- **任务状态持久化**：已结束的异步任务存 `data/jobs-state.json`，重启后仍可查询。
- 保留 0.1.3 的 120ms 句尾留白、强情感音色提示与固定质量评测资产。

## 质量与验证

- 0.1.4 ZIP 通过 `7z t`：34,860 文件 / 4,438 目录；包内 34,858 条 `SHA256SUMS.txt` 全部匹配。
- 0.1.5 源码验证（`pytest tests/studio tests/test_webui_syntax.py -q`）：**151 passed, 2 skipped**。
- 0.1.4 本机验证：源码 **116 passed, 2 skipped**；暂存便携包的 `.venv` 也跑通 **116 passed, 2 skipped**。0.1.3 的 `env_check.py`、20 个模型文件/6.76GB 哈希与真实模型 E2E 记录见 0.1.3 说明（0.1.4 模型与 runtime 未改）。
- 尚未在第二台干净 Windows 电脑验收，也没有公共可信代码签名；验收步骤和脚本见 [干净电脑验收指南](docs/studio/CLEAN_MACHINE_ACCEPTANCE.md)。
- 强情感音色漂移只做到提示与参数建议；模型层 F0 锚定、跨语种 happy 韵律、自动 WER 数字归一还在待办。

## 开发中

- 「模型管理」的「主模型」包括 IndexTTS 2 / 2.5、Qwen3-TTS 0.6B Base 和 Kokoro-82M。Qwen3-TTS 1.7B VoiceDesign 和 VoxCPM2 可作为独立的音色定制模型，与主模型按需切换或在硬件评估通过后同时常驻。各模型可独立下载、更新和保留历史提交。

- 当前源码可从工作台顶部打开「技术手册」，查看功能操作、术语和接口示例。

- `seed` 已并入 0.1.4：`/api/v1/tts` 和 `/api/v1/jobs` 都可传可选 seed。
- 其他候选：模型层 F0/说话人锚定、评分用 WER 数字归一、固定种子批量评测。

## 项目结构

```text
indextts/                  IndexTTS 2.5 推理与模型代码（上游）
studio/                    工作台的 API、异步任务、档案、输出和路径
webui.py                   Gradio 工作台界面
packaging/                 Windows 启动器、安装与签名脚本
scripts/                   env_check / verify_models / batch_tts / eval_quality 等
evals/quality/             固定用例、基线、盲听记录和 A/B 实验
docs/studio/               当前状态、使用说明、接口文档、开发记录
```

## 文档地图

| 文档 | 用途 |
|---|---|
| [CURRENT.md](docs/studio/CURRENT.md) | **唯一当前状态入口**：版本、哈希、验证范围、已知局限 |
| [使用说明](docs/studio/使用说明.md) | 安装、启动、工作台操作、API 和数据目录 |
| [技术手册](docs/studio/技术手册.md) | 当前源码的功能操作、参数释义、API、维护与排障 |
| [接口文档](docs/studio/接口文档.md) | `/api/v1/tts` 与异步任务所有字段、示例和限制 |
| [0.1.5 便携版说明](docs/studio/0.1.5便携版说明.md) | 版本变化、启动和校验方法 |
| [干净电脑验收指南](docs/studio/CLEAN_MACHINE_ACCEPTANCE.md) | 在另一台 Windows 电脑一键验收 |
| [许可与声音授权注意事项](docs/studio/LICENSE_AND_VOICE_NOTES.md) | 模型许可、声音授权、第三方声明提醒 |
| [开发记录](docs/studio/DEVELOPMENT.md) | 历史、实现细节、实验和已知问题 |
| [评测基线](evals/quality/baselines/0.1.2/README.md) · [A/B 实验](evals/quality/experiments/emotion_guard_0.1.3/README.md) | 固定评测结果与盲听证据 |
| [历史归档](docs/studio/archive/README.md) | 0.1.1 / 0.1.2 / 0.1.3 旧交付记录（不是当前下载） |

## 许可与声音

IndexTTS / bilibili indextts2 的模型权重和上游代码受 **bilibili Model Use License Agreement** 约束；根 `LICENSE`、`LICENSE_ZH.txt`、`DISCLAIMER` 为原文。只能使用你有权克隆的声音；公开分发前请先看 [许可与声音授权注意事项](docs/studio/LICENSE_AND_VOICE_NOTES.md)（不是法律意见）。

## 上游与致谢

基于 [index-tts/index-tts](https://github.com/index-tts/index-tts) 的 IndexTTS 2.5。上游 README 原文保留在 [README_UPSTREAM.md](README_UPSTREAM.md)；本仓库的 `studio` 改动、下载、版本和状态以本页与 [CURRENT.md](docs/studio/CURRENT.md) 为准。
