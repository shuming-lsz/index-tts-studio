# 声笺当前交付状态

最后更新 2026-12-31

## 声笺 1.0 轻量版

- Windows x64 安装包约 104 MiB。[GitHub Release](https://github.com/shuming-lsz/index-tts-studio/releases/tag/v1.0) · [安装包](https://github.com/shuming-lsz/index-tts-studio/releases/download/v1.0/Shengjian-Lite-Setup-1.0.exe) · [SHA-256 校验文件](https://github.com/shuming-lsz/index-tts-studio/releases/download/v1.0/SHA256SUMS.txt)
- 首次打开「声笺轻量版」后，确认联网准备运行依赖。应用会检查本机模型。缺少模型时，在「模型管理」中下载 IndexTTS 2.5 或其他所需模型，点「设为下次启动模型」，然后重新打开声笺。
- 安装和启动细节见[使用说明](使用说明.md#windows-轻量版)，接口用法见[接口文档](接口文档.md)。

## 历史便携发行包

- 已发布的 0.1.5 Windows x64 ZIP 使用旧名 IndexTTS Studio，内含运行环境及 IndexTTS 2.5 模型。首次解压后运行 `start-portable.cmd`。
- 百度网盘：[IndexTTS-Studio-0.1.5-Portable-Windows-x64.zip](https://pan.baidu.com/s/1zkHY5mMv6zfCoMaZ78utGQ?pwd=1234) · 提取码 `1234`
- 大小：10,303,131,739 字节（约 9.60 GiB）
- SHA-256：`ed9f7ccca08721e166c4bc90d7f446b8640e42067895c6fe5d0a11d218df4798`
- [0.1.5 便携版说明](0.1.5便携版说明.md) · [使用说明](使用说明.md) · [接口文档](接口文档.md)
- 历史下载版本见 [0.1.4 便携版说明](0.1.4便携版说明.md)。

## 主要功能

- 模型管理、下载进度与断点续传。
- 音色定制试听、负面提示词、音色档案复用与双模型硬件评估。
- 按角色保存成品、选择性复制与迁移。
- 可恢复批次、按原设置重生成和内置技术手册。

## 已验证到哪一步

- 开发机：Windows 10、RTX 4060 Laptop 8GB、torch 2.8.0+cu128、low_vram。
- 1.0 验证了启动器和工作台的版本号、0.1.5 原地升级、数据保留和卸载。
- 安装程序、启动器和卸载程序使用圆环科技部的自签名证书。
- 在开发机的独立目录验证了轻量安装、缺少模型时的下载引导、使用已有模型和卸载。真实 IndexTTS 2.5 的同步与异步合成通过。
- 0.1.5 轻量版在独立 Windows 11 24H2 虚拟机通过了图形安装、首次启动提示、Python 依赖下载和卸载。卸载后保留了运行环境及数据目录。
- 本地 ZIP 的 SHA-256 已与发布清单核对。

## 尚未验证 / 已知局限

- **没有公共可信代码签名**；Windows 可能提示未知发布者。
- 虚拟机的标准账户无法安装 Microsoft Visual C++ x64 运行库，尚未在该环境验证模型管理页面。轻量版现在会在下载 Python 依赖前检查运行库并提供微软官方安装入口。
- 跨性别/跨音域情感参考仍可能拉低基频，目前只能靠提示与参数选择缓解，未做模型层 F0 锚定。
- 跨语种 happy 韵律偏弱、自动 WER 数字归一仍未做。
- 许可证：上游 bilibili 模型使用许可有额外条款，分发/商用前需确认合规并取得声音授权。

## 待完成的验证

- 另一套支持 CUDA 的显卡及驱动环境还需复验真实合成，步骤见[干净 Windows 验收指南](CLEAN_MACHINE_ACCEPTANCE.md)。
- 许可与声音授权：先看 [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)；公共可信签名、律师意见和完整第三方 NOTICE 审计仍需人工。

## 相关入口

- [干净 Windows 电脑验收指南](CLEAN_MACHINE_ACCEPTANCE.md)
- [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)
- [开发说明与历史](DEVELOPMENT.md)
- [固定评测与盲听基线](../../evals/quality/baselines/0.1.2/README.md)
- [强情感 A/B 实验](../../evals/quality/experiments/emotion_guard_0.1.3/README.md)
- [历史归档](archive/README.md)
