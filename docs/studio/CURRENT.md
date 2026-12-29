# IndexTTS Studio 当前状态

最后更新：2026-12-29

> 这是唯一的当前状态入口。旧版本记录只在 [archive](archive/README.md)，其中数字与下载链接不代表现在。

## 当前版本

- 版本：**IndexTTS Studio 0.1.4**（模型 IndexTTS 2.5）
- 交付文件：`dist\IndexTTS-Studio-0.1.4-Portable-Windows-x64.zip`
- 大小：**10,302,931,939 字节**；SHA-256：`ed1981663ed9ae2af13dd6da667e83bdf0573dc1459484b059f6f57ee14ae3b4`
- dist 哈希清单：`dist\SHA256SUMS.txt`（dist 是本地发布目录，不在 Git 里）
- 百度网盘下载：[IndexTTS-Studio-0.1.4-Portable-Windows-x64.zip](https://pan.baidu.com/s/1Je2l61ttMEiOjwwAvKS8Tw?pwd=1234) · 提取码 `1234`
- 详细说明：[0.1.4 便携版说明](0.1.4便携版说明.md)；操作：[使用说明](使用说明.md)；接口：[接口文档](接口文档.md)

## 怎么开始

1. 把 ZIP 完整解压到约 20GB 可用空间的新目录（不要在 ZIP 预览里运行）。
2. 首次双击 `start-portable.cmd`，它把 `.venv\pyvenv.cfg` 重定位到当前解压目录并打开窗口。
3. 顶部有「API 文档」链接，「API 管理」在第三个标签页；默认地址 http://127.0.0.1:7860/ ，若端口占用会自动选下一个。
4. 自检：`scripts\env_check.py`；模型哈希：`scripts\verify_models.py --hash`。

## 0.1.4 包含的更新

- **随机 seed**：`/api/v1/tts` 和 `/api/v1/jobs` 支持可复现 seed（-1 为随机）。
- **后期处理**：可选峰值归一化（-1 dBFS）和裁剪首尾静音（-45 dBFS，留 80ms 余量）。
- **字幕 SRT**：`POST /api/v1/subtitles` 和界面「字幕 SRT（Whisper）」，本机 Whisper small（CPU）。
- **原生文件夹选择**：输出设置默认/本次路径都有「📁 更改」按钮。
- **多版本对比试听**：生成历史可多选 2–6 条，按 A–F 编号载入多个播放器。
- **界面更新**：快速示例/历史改下拉并在滚动时自动锚定；输出设置与情感控制改为浮层，高级参数展平；API 管理移入第三个标签页，内嵌管理台与输出设置同步绝对路径、文件夹选择和自动高度；深浅色主题和浅色灰色配色同步，设置弹窗收紧居中；原生启动加载页跟随上次主题。
- **任务状态持久化**：已结束异步任务存 `data\jobs-state.json`，重启后仍可查询。
- 保留 0.1.3 的 120ms 句尾留白、强情感提示和固定质量评测资产。

## 已验证到哪一步

- 开发机：Windows 10、RTX 4060 Laptop 8GB、torch 2.8.0+cu128、low_vram。
- 0.1.4 源码：**116 passed, 2 skipped**。
- 0.1.4 ZIP：`7z t` 通过；包内 **34,858 条** `SHA256SUMS.txt` 复验通过（0 missing / 0 mismatch）。
- `IndexTTS 2.5.exe`：FileVersion/ProductVersion = 0.1.4，由 **圆环科技部本地自签名**证书签名；状态为 UnknownError（不受公共 CA 信任）。

## 尚未验证 / 已知局限

- **没有在第二台干净 Windows 电脑/虚拟机实际安装验证**。
- **没有公共可信代码签名**；Windows 可能提示未知发布者。
- 跨性别/跨音域情感参考仍可能拉低基频，目前只能靠提示与参数选择缓解，未做模型层 F0 锚定。
- 跨语种 happy 韵律偏弱、自动 WER 数字归一仍未做。
- 许可证：上游 bilibili 模型使用许可有额外条款，分发/商用前需确认合规并取得声音授权。

## 对外发布前还缺的

- 第二台干净电脑验收：按 [干净 Windows 电脑验收指南](CLEAN_MACHINE_ACCEPTANCE.md) 运行 `scripts\clean_machine_acceptance.cmd --zip <ZIP>` 并手动确认 GUI。
- 许可与声音授权：先看 [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)；公共可信签名、律师意见和完整第三方 NOTICE 审计仍需人工。

## 相关入口

- [干净 Windows 电脑验收指南](CLEAN_MACHINE_ACCEPTANCE.md)
- [许可与声音授权注意事项](LICENSE_AND_VOICE_NOTES.md)
- [开发说明与历史](DEVELOPMENT.md)
- [固定评测与盲听基线](../../evals/quality/baselines/0.1.2/README.md)
- [强情感 A/B 实验](../../evals/quality/experiments/emotion_guard_0.1.3/README.md)
- [历史归档](archive/README.md)
