# IndexTTS Studio 当前状态

最后更新：2026-12-29

> 这是唯一的当前状态入口。旧版本记录只在 [archive](archive/README.md)，其中数字与下载链接不代表现在。

## 当前版本

- 版本为 **IndexTTS Studio 0.1.5**，默认模型为随包的 IndexTTS 2.5。
- 百度网盘：[IndexTTS-Studio-0.1.5-Portable-Windows-x64.zip](https://pan.baidu.com/s/1zkHY5mMv6zfCoMaZ78utGQ?pwd=1234) · 提取码 `1234`
- 大小：10,303,131,739 字节（约 9.60 GiB）
- SHA-256：`ed9f7ccca08721e166c4bc90d7f446b8640e42067895c6fe5d0a11d218df4798`
- [0.1.5 便携版说明](0.1.5便携版说明.md) · [使用说明](使用说明.md) · [接口文档](接口文档.md)
- 历史下载版本见 [0.1.4 便携版说明](0.1.4便携版说明.md)。

## 怎么开始

1. 把 ZIP 完整解压到约 20GB 可用空间的新目录（不要在 ZIP 预览里运行）。
2. 首次双击 `start-portable.cmd`，它把 `.venv\pyvenv.cfg` 重定位到当前解压目录并打开窗口。
3. 顶部有「模型管理」「技术手册」和「API 文档」。默认地址为 `http://127.0.0.1:7860/`，首选端口被占用时会自动更换。
4. 自检：`scripts\env_check.py`；模型哈希：`scripts\verify_models.py --hash`。

## 0.1.5 更新

- 模型管理、下载进度与断点续传。
- 音色定制试听、负面提示词、音色档案复用与双模型硬件评估。
- 按角色保存成品、选择性复制与迁移。
- 可恢复批次、按原设置重生成和内置技术手册。

## 已验证到哪一步

- 开发机：Windows 10、RTX 4060 Laptop 8GB、torch 2.8.0+cu128、low_vram。
- 启动器版本 0.1.5，使用圆环科技部本地自签名证书。
- 0.1.5 源码验证（`pytest tests/studio tests/test_webui_syntax.py -q`）：151 通过，2 跳过。
- 本地 ZIP 的 SHA-256 已与发布清单核对。

## 尚未验证 / 已知局限

- **没有在第二台干净 Windows 电脑/虚拟机实际安装验证**。
- **没有公共可信代码签名**；Windows 可能提示未知发布者。
- 跨性别/跨音域情感参考仍可能拉低基频，目前只能靠提示与参数选择缓解，未做模型层 F0 锚定。
- 跨语种 happy 韵律偏弱、自动 WER 数字归一仍未做。
- 许可证：上游 bilibili 模型使用许可有额外条款，分发/商用前需确认合规并取得声音授权。

## 待完成的验证

- 第二台干净 Windows 电脑验收。上一个版本的验收流程见[历史验收指南](CLEAN_MACHINE_ACCEPTANCE.md)。
- 许可与声音授权：先看 [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)；公共可信签名、律师意见和完整第三方 NOTICE 审计仍需人工。

## 相关入口

- [干净 Windows 电脑验收指南](CLEAN_MACHINE_ACCEPTANCE.md)
- [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)
- [开发说明与历史](DEVELOPMENT.md)
- [固定评测与盲听基线](../../evals/quality/baselines/0.1.2/README.md)
- [强情感 A/B 实验](../../evals/quality/experiments/emotion_guard_0.1.3/README.md)
- [历史归档](archive/README.md)
