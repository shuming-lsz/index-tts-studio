# 干净 Windows 验收指南

## 声笺 1.0 轻量版

使用未安装声笺的 Windows 10/11 x64 电脑或虚拟机，记录系统版本、安装包 SHA-256 和实际结果。从 [GitHub Release](https://github.com/shuming-lsz/index-tts-studio/releases/tag/v1.0) 获取安装包和 [SHA-256 校验文件](https://github.com/shuming-lsz/index-tts-studio/releases/download/v1.0/SHA256SUMS.txt)。

1. 运行轻量版安装程序，检查开始菜单入口，并确认安装目录尚无 `.venv`、`checkpoints` 和模型数据。
2. 从开始菜单启动。缺少 Microsoft Visual C++ x64 运行库时，确认软件在下载 Python 依赖前给出微软官方入口。安装运行库并重启后，检查运行依赖的联网提示和下载过程。
3. 环境就绪后，确认工作台直接打开「模型管理」。下载所选模型，设为下次启动模型并重启。在支持该模型的硬件上生成一段语音，检查播放与导出。
4. 卸载后核对启动入口已移除，模型和用户数据仍可供重装使用。记录 Windows 对证书的信任状态。

虚拟机可单独记录安装、启动提示和模型管理结果。真实 GPU 合成以提供受支持显卡和驱动的环境实测为准。

## 历史 0.1.4 便携版

这份指南对应 `scripts\clean_machine_acceptance.py` / `scripts\clean_machine_acceptance.cmd`。它是 0.1.4 发布后的验收辅助，**不在 0.1.4 ZIP 内**；先把这两个文件复制到解压目录的 `scripts\` 再运行。

## 需要准备

- 另一台 Windows 10/11 x64 电脑，NVIDIA 显卡（推荐 8GB 显存及以上）与已安装的显卡驱动。
- 约 20GB 可用空间，以及下面这个 ZIP：
  `IndexTTS-Studio-0.1.4-Portable-Windows-x64.zip`
  SHA-256 与大小：见发布目录 `dist\SHA256SUMS.txt`。
- 把本仓库的 `scripts\clean_machine_acceptance.py`、`scripts\clean_machine_acceptance.cmd` 一并带到那台电脑。

## 操作步骤（建议先断网）

1. 把 ZIP 解压到一个**新的带空格路径**，例如 `D:\IndexTTS Studio Test 0.1.4`。
2. 把上面两个验收文件复制进解压目录的 `scripts\`。
3. 打开命令提示符或 PowerShell，进入解压出来的顶层目录（包含 `webui.py` 和 `start-portable.cmd` 的那一层）。
4. 执行（ZIP 路径换成实际位置，带空格要保留引号）：

   ```bat
   scripts\clean_machine_acceptance.cmd --zip "D:\Downloads\IndexTTS-Studio-0.1.4-Portable-Windows-x64.zip"
   ```

   也可以直接双击 `scripts\clean_machine_acceptance.cmd`；它会自动在 ZIP 旁边、桌面、下载目录找同名 ZIP，找不到就把 ZIP 哈希标成 SKIP。

5. 等待约 2–5 分钟。脚本会先调用包内 `finalize_install.py` 把 `.venv` 重定位到当前目录，然后自动运行：
   - `studio.__version__` 必须是 0.1.4；
   - 下载 ZIP 的字节数和 SHA-256；
   - 包内 `SHA256SUMS.txt` 的 34,860 条文件哈希；
   - `scripts\env_check.py`（CUDA、WebView2、ffmpeg、磁盘等）；
   - `scripts\verify_models.py --hash`（20 个模型文件，6.76GB）；
   - `pytest tests\studio -q`（0.1.4 是 116 passed, 2 skipped）；
   - `scripts\test_real_model.cmd`（真实模型同步 API + 异步任务 E2E，0.1.4 是 2 passed）。
6. 脚本结束会打印 `OVERALL: PASS` 或 `FAIL`，并把两种报告写到桌面：
   - `IndexTTS-0.1.4-acceptance-<主机名>-<时间>.md`：给人看的摘要和人工确认清单；
   - `IndexTTS-0.1.4-acceptance-<主机名>-<时间>.json`：详细机器结果；
   - 同名前缀的 `*.log` 和 `*-e2e.json` 日志。
7. 还需手动做这些图上确认（报告里也有未勾选清单）：
   - 双击 `start-portable.cmd`，窗口正常打开，页面能看到 0.1.4 提示；
   - 页面里生成一条中文语音并播放成功；
   - 关闭后重新打开，再生成一次；
   - 断网后再启动一次，确认不需要联网补下载；
   - 把生成的 `.md`、`.json` 和日志发回给我分析。

可选参数：`--skip-manifest`（不查 34,860 条文件哈希）、`--skip-model-hash`、`--skip-pytest`、`--skip-e2e`、`--report-dir <目录>`。正常验收不建议跳过。

## 结果的含义与边界

- 主机的 CPU 计数可能不同，`pytest` 的通过数以本机输出为准（0.1.4 应为 116 passed, 2 skipped）。
- 脚本只读取/哈希、调用项目已有检查；不安装软件、不改源码。
- 它不会启动原生窗口，GUI 与页面生成必须按上面的手动清单确认。
- 若没有 NVIDIA 显卡或没有驱动，`env_check.py` 会失败，真实 E2E 也无法通过——这是环境不满足，不是包损坏。
- 如果没有第二台机器，不能用本机测试冒充“干净电脑已验证”；开发机上的自测只覆盖脚本自身逻辑。
- 当前开发机自测结果（不是另一台机器）：验收脚本能生成报告，`OVERALL: PASS`，其中包内清单因在源码目录运行而用 `--skip-manifest` 跳过。
