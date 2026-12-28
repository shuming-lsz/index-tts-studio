# IndexTTS Studio 当前状态

最后更新：2026-12-28

> 这是唯一的当前状态入口。旧版本记录只在 [archive](archive/README.md)，其中数字与下载链接不代表现在。

## 当前版本

- 版本：**IndexTTS Studio 0.1.3**（模型 IndexTTS 2.5）
- 交付文件：`dist\IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip`
- 大小：**10,279,922,739 字节**（约 9.574 GiB）
- SHA-256：`50994934b7519c56c3ecda816a8ccfecb2ba188cca45a9c97c1d8d32449ca932`
- 百度网盘下载：[IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip](https://pan.baidu.com/s/1Wm0B1pwXJRxjU9EVpdSiaw?pwd=1234) · 提取码 `1234`（下载后核对大小与 SHA-256）
- dist 哈希清单：`dist\SHA256SUMS.txt`（dist 是本地发布目录，不在 Git 里）
- 详细说明：[0.1.3 便携版说明](0.1.3便携版说明.md)；操作：[使用说明](使用说明.md)；接口：[接口文档](接口文档.md)

## 怎么开始

1. 把 ZIP 完整解压到约 20GB 可用空间的新目录（不要在 ZIP 预览里运行）。
2. 首次双击 `start-portable.cmd`，它把 `.venv\pyvenv.cfg` 重定位到当前解压目录并打开窗口。
3. 画面上方「API 文档／API 管理」可用；默认地址 http://127.0.0.1:7860/ ，若端口占用会自动选下一个。
4. 自检：`scripts\env_check.py`；模型哈希：`scripts\verify_models.py --hash`。

## 0.1.3 包含的修复

- 0.1.1–0.1.2 的 API 限流边界修复、仅回环监听、共享生成锁、Key 哈希、异步任务清理、Windows Studio CI。
- **120ms 句尾安全留白**：IndexTTS 2.5 非流式最终输出在 20ms 淡出后补 120ms 静音；24 条固定用例复验尾部静音最低 123.4ms（旧 3.9ms），4 条人工听感确认全部通过。
- **强情感音色提示**：UI 五种语言与 API 文档提醒——先从 0.65 及以下试起，强向量/情感参考可能改变音高音色；跨性别/跨音域尽量选同性别或音域相近的情感参考；不硬裁用户权重，不改默认 `emo_alpha=0.65`。
- **固定质量评测**：24 条五语种用例、Whisper CER/WER、WavLM 相似度、人工盲听 4.27/5、强情感 A/B 与 0.1.2 基线都在 `evals/quality/`。

## 已验证到哪一步

- 开发机：Windows 10、RTX 4060 Laptop 8GB、torch 2.8.0+cu128、low_vram。
- 0.1.3 最终 ZIP：`7z t` 通过（34,678 文件 / 4,419 目录）；全量解压到带空格新路径后包内 SHA256SUMS 34,676 条全部匹配；`env_check.py` 通过；**73 passed, 2 skipped**；`start-portable.cmd` 重定位成功、health ok；真实 TTS 生成 5.66s WAV（尾静音约 217ms）。
- 暂存包上运行 `scripts\test_real_model.cmd`：**2 passed in 40.27s**（同步 3.510s 音频、异步 1.676s 音频）。
- GitHub Actions：Studio CI 成功（见 GitHub Actions 页）。
- 签名：`IndexTTS 2.5.exe` 的 FileVersion/ProductVersion = 0.1.3，由 **圆环科技部本地自签名**证书签名；状态为 UnknownError（不受公共 CA 信任）。

## 尚未验证 / 已知局限

- **没有在第二台干净 Windows 电脑/虚拟机实际安装验证**。
- **没有公共可信代码签名**；Windows 可能提示未知发布者。
- 跨性别/跨音域情感参考仍可能拉低基频（如 024 的女声配低频 emo_sad），目前只能靠提示与参数选择缓解，未做模型层 F0 锚定。
- 尚无固定随机种子；A/B 每档 3 次独立采样，样本小。跨语种 happy 韵律偏弱、自动 WER 数字归一仍未做。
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
