# IndexTTS Studio 0.1.3

> IndexTTS 2.5 的本地 Windows 声音工作台。**这是基于上游的自用分叉，不是 IndexTTS 官方仓库。**

当前交付是一个可离线运行的便携整包（模型、Python 运行时、WebUI、原生启动器都在包内），面向 Windows 10/11 x64 与 NVIDIA 显卡。它的特点是把零样本声音克隆、音色档案、多情感控制、原生窗口和本地 REST API 放在一个本地应用里。

## 当前状态

- 版本：**0.1.3**
- 便携包：`dist\IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip`（约 9.57 GiB，本目录是本地发布目录，不进 Git）
- 百度网盘下载：[IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip](https://pan.baidu.com/s/1Wm0B1pwXJRxjU9EVpdSiaw?pwd=1234) · 提取码 `1234`（ZIP 超过 GitHub 单附件 2 GiB 上限，故走网盘）
- SHA-256：`50994934b7519c56c3ecda816a8ccfecb2ba188cca45a9c97c1d8d32449ca932`
- 权威状态、验证范围与已知局限：[docs/studio/CURRENT.md](docs/studio/CURRENT.md)
- 变更与使用：[0.1.3 便携版说明](docs/studio/0.1.3便携版说明.md) · [使用说明](docs/studio/使用说明.md) · [接口文档](docs/studio/接口文档.md)

## 主要功能

- 零样本声音克隆：5–15 秒参考人声，支持中文、英语、日语、西班牙语、阿拉伯语。
- 三种情感控制：与参考相同、情感参考音频、8 维情感向量（喜/怒/哀/惧/厌恶/低落/惊喜/平静）。
- 原生 Windows 启动器（加载页、自动开 WebUI、关闭释放显存）；控制台备用入口。
- 音色档案、输出音频管理、本地 REST API 与 API 文档页、异步任务与 API Key 限制。
- 固定 24 条五语种质量评测（Whisper CER/WER、WavLM 相似度、音频健康指标）与人工盲听基线。

## 0.1.3 修复

- 非流式 IndexTTS 2.5 最终输出追加 **120ms 句尾安全留白**（24 条复验，4 条人工听感确认通过）。
- 情感面板与文档新增音色提示（五种语言）：强情感可能改变音高音色；跨性别/跨音域时尽量选同性别或相近音域的情感参考。没有硬裁用户权重，默认 `emo_alpha=0.65` 不变。
- 0.1.2 的 API 限流边界修复、共享生成锁、仅回环监听、Key 哈希、异步任务清理与 Windows Studio CI 保留。

## 快速开始（便携包）

1. 把 ZIP 完整解压到约 20GB 可用空间的新目录，例如 `D:\IndexTTS-Studio-0.1.3-Portable`。不要在压缩包预览里直接运行。
2. 首次双击 `start-portable.cmd`；它把 `.venv\pyvenv.cfg` 重定位到当前目录并打开窗口。之后也可直接双击 `IndexTTS 2.5.exe`。
3. 默认 WebUI：http://127.0.0.1:7860/ （如端口占用会自动换下一个），API 文档在 `/api/v1/docs`。
4. 环境自检：`scripts\env_check.py`；模型哈希：`scripts\verify_models.py --hash`。

## 验证概览

- 最终 ZIP： `7z t` 通过（34,678 文件 / 4,419 目录），解压后包内 SHA256SUMS 34,676 条全部匹配。
- Windows 10 + RTX 4060 Laptop 8GB：`env_check.py` 通过、模型 20 files/6.76GB SHA-256 通过、`73 passed, 2 skipped`、真实模型 E2E `2 passed`、`start-portable.cmd` health OK、实际生成 5.66s WAV。
- GitHub Actions：Studio CI 已通过。
- **尚未**在第二台干净 Windows 电脑实际验收；**没有公共可信签名**（当前为本地自签名，Windows 可能提示未知发布者）。

## 发布与质量

- [当前状态](docs/studio/CURRENT.md)（唯一当前入口）
- [干净 Windows 电脑验收指南](docs/studio/CLEAN_MACHINE_ACCEPTANCE.md)
- [许可与声音授权注意事项](docs/studio/LICENSE_AND_VOICE_NOTES.md)
- [开发记录与历史](docs/studio/DEVELOPMENT.md)
- [固定评测与盲听基线](evals/quality/baselines/0.1.2/README.md)
- [强情感 A/B 实验](evals/quality/experiments/emotion_guard_0.1.3/README.md)
- 旧版本交付记录：[archive](docs/studio/archive/README.md)

## 许可与声音

IndexTTS / bilibili indextts2 的模型权重和上游代码受 bilibili Model Use License Agreement 约束；根 `LICENSE`、`LICENSE_ZH.txt`、`DISCLAIMER` 为原文。只能使用你有权克隆的声音；公开分发前先看 [许可与声音授权注意事项](docs/studio/LICENSE_AND_VOICE_NOTES.md)（不是法律意见）。

## 上游

上游项目：[index-tts/index-tts](https://github.com/index-tts/index-tts)。上游 README 原文保留在 [README_UPSTREAM.md](README_UPSTREAM.md)，入口/下载/状态以本页和 `docs/studio/CURRENT.md` 为准。
