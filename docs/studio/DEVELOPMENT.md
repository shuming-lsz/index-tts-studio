# IndexTTS Studio 开发说明

本仓库是在上游 [index-tts](https://github.com/index-tts/index-tts) 之上维护的本地分支，分支名 `studio`。
基线：`d9e41aa`（上游 main）；本地定制从 `ade7463` 开始；重构在 `9ed349d`；启动器加固在 `6f3b892`。

## 目录结构

```
webui.py                  入口（上游文件，Studio 的必要接入修改保留在这里）
studio/
  api.py                  REST API + API 管理台
  voice.py                音色素材库、参考音频启发式评分
  output.py               输出格式、输出目录设置、ffmpeg 查找
  paths.py                数据目录的唯一来源
  runtime.py              共享生成锁 + 按推理作用域设置 tts.gr_progress
  ui/studio-ui.js|css     工作台界面定制
packaging/
  tts_window.py           原生窗口启动器（被冻结进 exe，必须自包含）
  build.ps1               可复现的 PyInstaller 构建脚本
  build_installer.ps1     查找 ISCC 并编译 installer.iss
  installer.iss           离线版和轻量版安装脚本（Inno Setup 6.7+）
  version_info.txt        exe 版本资源（0.1.2）
  model_manifest.json     20 个模型文件的 size + SHA-256
  ChineseSimplified.isl   安装向导简体中文翻译
  app.ico / app-icon.png  图标
docs/studio/              使用说明、接口文档、本文档
scripts/
  test.cmd                一键测试入口
  dev_server.py           控制台模式启动器（start-webui.cmd 调用，同样自动找路径/端口）
  env_check.py|cmd        环境自检（CUDA/显存/模型/WebView2）
  verify_models.py        按 manifest 校验模型（--hash 做 SHA-256）
  download_models.py      模型缺失/损坏时重下（HF 断点续传 + 校验）
  generate_model_manifest.py  从 checkpoints/ 重建 manifest
  finalize_install.py     安装后重写 .venv 的 Python 路径（Inno [Run] 调用）
tests/studio/             不加载模型的自动化测试
data/                     ★ 运行数据（gitignore）
  studio-settings.json   输出设置
  api-keys.json          API Key（明文，仅本机）
  outputs/               输出、预设、临时文件
  logs/                  launcher.log、webui-window.log
  webview2/              WebView2 配置/缓存/主题本地状态
runtime/
  python/                 ★ 随附 CPython 3.11.13 基础运行时（gitignore，74 MB）
  bin/ffmpeg.exe          ★ 随附 ffmpeg（gitignore，148 MB）
checkpoints/              ★ 模型（gitignore，6.76 GB；缺可选 qwen）
.venv/                    ★ 虚拟环境（gitignore，8.3 GB），home 指向 runtime/python
dist/                     ★ 构建产物（gitignore）
dev-artifacts/            ★ 本地归档（gitignore）：旧截图、旧 exe 备份、一次性脚本
```

## 数据目录与路径

- 默认 `data/`，即 `<项目目录>/data`；设置环境变量 `INDEXTTS_STUDIO_DATA` 可以整体改到别处（相对路径相对项目目录）。
- `studio/paths.py` 是唯一入口，不要在业务代码里再拼 `current_dir / "outputs"`；启动器里有一份等价的 `studio_data_dir()`（冻结 exe 不能导入 studio 包）。
- 当前布局：`data/studio-settings.json`、`data/api-keys.json`、`data/outputs/`、`data/outputs/presets/<档案>/`、`data/outputs/api_tmp/`、`data/outputs/gradio_tmp/`、`data/outputs/tasks/`、`data/logs/`、`data/webview2/`。
- `default_output_dir` 是相对 data 根目录的路径（默认 `outputs`）；用户填绝对路径时行为不变。
- 上游预设目录默认是 `<repo>/outputs/presets`，在 `webui.py` 导入后通过 `indextts.utils.presets.PRESETS_DIRNAME` 覆盖到 data 目录。
- 旧的 `outputs/`、`studio-settings.json`、`api-keys.json`、`logs/` 已在步骤 1/2 搬入 `data/`；根目录不再有 `logs/`。

### 启动器路径解析（packaging/tts_window.py）

- 安装目录：`INDEXTTS_HOME` → exe 所在目录及其候选祖先/子目录 → 源码位置 → 当前目录；判断依据是存在 `webui.py` 和 `.venv/Scripts/python.exe`。
  轻量版使用启动器所在目录，凭安装时生成的 `packaging/lightweight-install.txt`、随附 Python 和 uv 识别安装，即使 `.venv` 尚未创建。源码目录只存放标记模板 `packaging/lightweight-install.txt.in`。
- 中文路径：wetext 的 C++ FST 加载不认非 ASCII 路径。`choose_workdir()` 优先复用已有 Junction（例如 `D:\IndexTTS`），其次在盘符根创建 `IndexTTS` / `IndexTTS_Studio`，再退回 Windows 8.3 短路径；都失败才原路径运行。可用 `INDEXTTS_WORKDIR` 手动指定（必须指向同一目录）。
- 端口：`_preferred_port()` 读 `INDEXTTS_PORT`（默认 7860）；`find_existing_instance()` 扫描 10 个端口找健康实例并复用；`choose_port()` 用 bind 探测下一个空闲端口。
- 就绪检查：`fetch_health(port)` 请求 `/api/v1/health` 并校验 `status=ok` 且 `service` 含 `IndexTTS`，不再用首页 200 判断。
- 单实例：每会话命名互斥量；再次双击会激活已有窗口。如果是外部启动的后端（没有启动器互斥量），则直接复用该地址且关闭窗口不会停止它。
- 关闭：只对 `state["proc"]`（本启动器自己 Popen 的子进程）先 `taskkill /T` 等 3 秒，再 `/T /F`。

## 环境变量

| 变量 | 作用 |
|---|---|
| `INDEXTTS_HOME` | 安装目录（默认自动推断） |
| `INDEXTTS_WORKDIR` | 中文路径时要用的 ASCII 工作目录 |
| `INDEXTTS_PORT` | 首选端口，默认 7860 |
| `INDEXTTS_STUDIO_DATA` | 数据目录，默认 `data` |
| `INDEXTTS_FFMPEG` | 指定 ffmpeg.exe；查找顺序：该变量 → `runtime/bin/ffmpeg.exe` → PATH |
| `INDEXTTS_API_KEY` | 固定 API Key |

## 常用命令

```powershell
cd D:\AI工具\声笺
# 一键测试（不加载模型、不占显存；FastAPI TestClient + FakeTTS）
scripts\test.cmd

# 控制台模式（自动找目录/ASCII 工作目录/端口，自动开浏览器）
start-webui.cmd

# 手动启动：必须走 ASCII Junction 路径，否则 wetext 会在中文路径上报错
cd /d D:\IndexTTS
.venv\Scripts\python.exe -u webui.py --host 127.0.0.1 --port 7860

# 重打启动器 exe（需要 packaging\.buildenv；产物为根目录的 声笺.exe）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1

# 重打离线安装包（需要 Inno Setup 6.7+；产物 dist\声笺-Setup-1.0.exe）
# 未装时：winget install --id JRSoftware.InnoSetup --exact
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1

# 环境自检 / 模型校验 / 修复
scripts\env_check.cmd
.venv\Scripts\python.exe scripts\verify_models.py --hash
.venv\Scripts\python.exe scripts\download_models.py
```

测试依赖 pytest 9（已装在 `.venv`；`requirements-dev.txt` 有记录）：`uv pip install --python .venv\Scripts\python.exe pytest`。

## 测试范围（tests/studio，65 项 CPU 测试 + 2 项显式开启的真实模型验收）

- `test_paths.py`：数据目录默认值、环境变量覆盖、目录创建。
- `test_output.py`：设置读写、相对目录解析、唯一文件名、WAV 导出、ffmpeg 查找顺序。
- `test_api.py`：健康检查、鉴权、API Key 管理（仅本机）、TTS 参数校验与成功路径（FakeTTS）、向量解析、输出设置。
- `test_voice.py`：素材入库、去重、排序、删除（合成音频实际跑启发式分析）。
- `test_launcher.py`：find_root、data 目录对齐、忙端口自动跳过、health 探针、已有实例识别、源码静态检查。
- `test_static_wiring.py`：webui 接入编译检查、默认只监听回环地址、进度槽与队列参数、UI 资源位置、安装包脚本静态检查。
- `test_runtime.py`：`inference_slot` 串行化生成并阻止等待请求提前写共享 `gr_progress`。
- `test_model_manifest.py`：manifest 结构、大小/SHA-256 校验逻辑、finalize_install 重写 venv home。
- `test_jobs.py`：JobQueue 成功/失败、进度、队列上限、排队取消、运行中 best-effort 取消。
- `test_api_step4.py`：Key 哈希存储与迁移、query 参数拒绝、限流、上传数量/总量限制、管理接口跨站拒绝、jobs API 全流程与鉴权、排队取消与启动残留清理。
- `test_history_and_stats.py`：history.jsonl 读写/轮转，api-stats.json 持久化。
- `test_real_model_e2e.py`：默认 skip；`INDEXTTS_RUN_REAL_MODEL=1`（`scripts\test_real_model.cmd`）时真正启动模型，验证同步 API、异步任务、WAV 信号指标、历史/统计。

CPU 测试全部使用 `tmp_path`，不会往真实 `data/` 写东西。真实模型验收会临时拉起 webui 并设置独立的 `INDEXTTS_STUDIO_DATA`，同样不碰真实 `data/`。

## 进度

- [x] 第 1 步：`studio/` 包、数据目录、git 基线（`ade7463`）、测试。
- [x] 第 2 步：启动器加固 + 路径独立 + 随附 ffmpeg + exe 版本信息 + 构建脚本。
- [x] 第 3 步：离线安装包 / 模型校验与修复 / 卸载保留数据（本机安装到新目录验证；尚未在第二台电脑或虚拟机验证）。
- [x] 第 4 步：异步任务 API、批量与历史、Key 哈希、限流、统计持久化。
- [x] 第 5 步：0.1.1 圆环科技部自签名、压缩精简安装包、真实模型端到端验收、页脚收尾。

> 上面第 1–4 步的版本号/体积/测试数是 0.1.0 时期的历史记录；当前状态以第 5 步为准。

## 第 3 步：离线安装包（Inno Setup）

构建轻量版时先运行 `packaging/build.ps1` 重新生成启动器，再执行 `powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -Lightweight`。构建机的 PATH 需有 `uv.exe`，产物是 `dist\声笺-轻量版-安装程序-1.0.exe`。构建脚本在签名校验后把轻量版的 SHA-256 写入 `dist\SHA256SUMS.txt`。首次确认后，启动器用包内 uv 按 `uv.lock` 安装 WebUI 依赖，导入校验成功后记录锁文件指纹。轻量版默认使用端口 7870，模型检测和下载使用工作台的模型管理服务。

- 产物：`dist\IndexTTS-Studio-Setup-0.1.0.exe`。`PrivilegesRequired=lowest`，默认 `%LOCALAPPDATA%\Programs\IndexTTS-Studio`，不需要管理员权限，可改路径；开始菜单/可选桌面图标/卸载入口。
- 安装包内容：源码（webui.py、studio/、indextts/、tools/、backends/、examples/、tests/studio、docs/studio、scripts/）+ 预编译启动器 `IndexTTS 2.5.exe` + `.venv` + `runtime\python` + `runtime\bin\ffmpeg.exe` + `checkpoints/` + docs。**不含** `data/`、`dev-artifacts/`、`.git`、`.buildenv`、`.github`。
- `data/` 不属于 `[Files]`，Inno 卸载只删除安装器放进去的文件，所以音色档案、设置、Key、输出、日志都会留在 `<安装目录>\data`。要彻底删就手动删 data。升级安装 `UsePreviousAppDir=yes`。
- 安装时 [Code] 检查 WebView2 Runtime 注册表；缺失时（非静默）提示用户并可选择继续。系统要求 Win10+/x64（`MinVersion=10.0`, `ArchitecturesAllowed=x64compatible`）。Inno 自带磁盘空间检查。
- **可迁移 venv**：Windows venv 的 `pyvenv.cfg` 里 home 是绝对路径。`runtime\python` 是 uv 管理的那份 CPython 3.11.13 的副本（74MB），当前 `.venv\pyvenv.cfg` 的 home 已改指它。安装后 [Run] 用 `runtime\python\python.exe scripts\finalize_install.py` 把 `{app}\.venv\pyvenv.cfg` 的 `home` 改成安装目录的 `runtime\python`，并删除指向构建机的 `_editable_impl_indextts.pth`。不要跳过这一步。
- 安装包模型全部随附，**不需要联网下载**。`packaging\model_manifest.json` 记录 20 个 checkpoint 文件的 size+sha256（`scripts\generate_model_manifest.py` 生成）；`scripts\verify_models.py --hash` 可复核。`scripts\download_models.py` 是可选修复：缺失时用 huggingface_hub 的 `snapshot_download`（断点续传/tqdm 进度）拉主模型，再调用上游 `ensure_models_available` 补 `hf_cache`，最后按 manifest 验证 SHA-256。默认 HF_ENDPOINT 用 hf-mirror。
- **减小体积**：删除了 `wheels\torch-2.8.0+cu128...whl`（3.3GB，torch 已安装），将不完整且低显存用不到的 `checkpoints\qwen0.6bemo4-merge`（47.7MB，只有 .incomplete）移到 `dev-artifacts\optional-models\`；`wheels` 的两个下载脚本移到 `dev-artifacts\wheels-scripts\`。安装 payload 约 15.5GB。
- `packaging\installer.iss` 用 `Compression=none` + `DiskSpanning=yes` + `DiskSliceSize=max`：离线 payload 超过 4.2GB，Inno 单 exe 不支持，所以产出 `dist\IndexTTS-Studio-Setup-0.1.0.exe`（约 7MB）+ 同目录 `IndexTTS-Studio-Setup-0.1.0-1.bin`（约 15.7GB）；**两个文件必须放在同一个文件夹一起用**。试过 `lzma2/fast`（约 3MB/s）和 `zip/1`（约 19MB/s）都太慢，为构建速度选择不压缩；0.1.1 已改回 `Compression=zip/1` 并精简，见第 5 步。
- 首次构建前 Inno 安装位置：`winget install --id JRSoftware.InnoSetup --exact`，ISCC 在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`。
- 构建日志在 `packaging\installer-build.log`（gitignore）；`dist\SHA256SUMS.txt` 记录 exe 与 bin 的 SHA-256。
- 0.1.0 安装包当时没有代码签名；0.1.1 起使用圆环科技部自签名，见第 5 步。


### 第 3 步验证（2026-12-27，本机）

- `ISCC` 编译 `installer.iss` 成功（168.6 秒）；产物 exe 7,076,333 字节 + bin 16,458,502,198 字节。
- 静默安装到全新目录 `D:\IndexTTS-Studio-InstallTest`（exit 0）：15.34GB / 50,388 文件，包含 `IndexTTS 2.5.exe`；`pyvenv.cfg` 的 home 已变成安装目录的 `runtime\python`，`_editable_impl_indextts.pth` 已删除，`data/` 在首次启动前不存在。
- 在安装目录运行 `scripts\test.cmd`：38 passed（24.6 秒，走安装后的 `.venv` 与 runtime Python）；`scripts\env_check.py` 通过：torch 2.8.0+cu128、CUDA true、RTX 4060 Laptop 8GB、20 个模型大小齐全、WebView2 已安装。
- 安装后的 exe 启动成功；`/api/v1/health` ok；真实 TTS 4.01 秒生成 1.87 秒音频，输出落在安装目录的 `data\outputs`；关闭窗口后 7860 释放、进程清空。
- 卸载（`unins000.exe /VERYSILENT`）exit 0：程序文件、开始菜单快捷方式和卸载注册表项都删掉，`data\outputs` 中的测试音频与 `data\logs` 保留。因为测试跑过，卸载后可能留下 `.pytest_cache`、空的 `prompts` 和 `packaging\__pycache__` 缓存，可手删。
- 局限：没有第二台干净 Windows 机器/VM 做“真冷启动”验证；本次是把整套环境安装到本机另一条纯 ASCII 路径，并确认 `.venv` 使用随附的 runtime Python，排除了对构建目录的依赖。

## 第 4 步：安全收尾 / 异步任务 / 历史

### API Key 与访问限制

- `data/api-keys.json` 版本 2：只存 `key_hash = sha256(secret)` 和 `key_masked`，**不存明文**；旧的 `key` 明文条目在首次 `_load_key_store()` 时自动迁移成哈希。`/reveal` 接口和管理台的「显示/复制」已删除；新建 Key 时响应里的 `secret` 只返回这一次。
- `_extract_api_key` 只读 `X-API-Key` / `Authorization: Bearer`，去掉了 URL `api_key` 查询参数。
- 限制常量在 `studio/api.py` 顶部：`MAX_TEXT_CHARS=4000`、`MAX_UPLOAD_BYTES=50MB`、`MAX_TOTAL_UPLOAD_BYTES=100MB`、`MAX_PROMPT_AUDIO_FILES=8`、`RATE_LIMIT_PER_MINUTE=60`、`MAX_PENDING_JOBS=8`。超限分别返回 413/429（429 带 Retry-After）。生成数值参数用 `Form(ge=, le=)` 约束，与界面滑块一致；`max_mel_tokens`/`max_text_tokens_per_segment` 上限来自加载的 `tts.cfg.gpt`。
- WebUI 的 `--host` 默认 127.0.0.1，CLI 启动前拒绝其他 host；API Key 只保护 REST 路由，不把 Gradio 页面当作可对外暴露的入口。管理写接口另校验 `Origin` / `Sec-Fetch-Site`，拒绝跨站浏览器请求。`register_studio_api` 中仍保留按 loopback 判断的 `_check_path_policy` 作为库级防线（health 返回 `local_paths_allowed`）。

### 异步任务

- `studio/jobs.py` 的 JobQueue：单 worker daemon 线程、FIFO、condvar；状态 queued/running/succeeded/failed/canceled；快照字段 progress(0–1)、stage、position、时间戳、summary、error、result；`_file` 等私有字段不出现在快照里。
- 接口（都在 `register_studio_api` 内）：`POST /api/v1/jobs`（202 + Location）→ `GET /api/v1/jobs/{id}` → `GET .../audio`；`POST .../cancel`；`GET /api/v1/jobs`。
- `studio/runtime.py` 的 `inference_slot(tts, progress)` 同时持有 `GENERATION_LOCK` 并设置 `tts.gr_progress`：WebUI、同步 API 和异步任务都只能进入该槽后写共享回调，避免等待中的 WebUI 请求覆盖正在跑的任务的进度回调。异步回调发现 `cancel_requested` 就抛 `JobCancelled`。排队任务取消立即生效；运行中取消依赖下一次进度回调（best effort）。
- 上传音频在提交时存到 `data/jobs/req_<随机>/`，成功导出到 data/outputs 后在 finally 删除工作目录；失败也清理。排队取消通过 `JobQueue(on_discard=...)` 立即删除其工作目录，`close()` 同样处理残留排队任务，注册 API 时清除上次进程遗留的 `req_*`。任务状态只在内存，重启即失效（输出文件保留）。
- 成功的同步 API / 任务 / UI 生成都会写 `data/history.jsonl`（最近 200 条，`studio/history.py`）。

### 统计、日志、UI、批量

- `_record_call` / `_record_failure` 更新后写 `data/api-stats.json`；启动时 `_restore_stats()` 还原累计统计与最近 20 条。
- 启动器 `_write_log` 在 launcher.log 达到 1MB 时轮转为 launcher.log.1；webui-window.log 每次启动重写。
- WebUI 主栏新增「生成历史 · 一键复用」Accordion：从 history.jsonl 选一条，可一键填回台词/语言/时长系数；每次生成后 `.then(refresh_history)` 刷新。
- `scripts/batch_tts.py`：读 UTF-8 文本文件（一行一条），逐条提交 /api/v1/jobs、轮询进度、可选 `--download-dir` 下载音频。
- API 文档页和 docs/studio/接口文档.md 已补：异步任务示例、限制、安全说明、生成历史。

### 验证（本机）

- `scripts\test.cmd`：52 passed（含 FakeTTS 全流程、队列上限/取消、限流、哈希迁移、路径策略、历史/统计）。
- 源码启动真实服务：Gradio config 含「生成历史」组件（渲染无错）；`GET /api/v1/jobs` 正常。提交真实 async job：202 → progress → succeeded（4.39 秒，2.23 秒音频）；`/audio` 返回 RIFF WAV；输出落在 data/outputs；history.jsonl 与 api-stats.json 有记录。测试后删除了测试记录/输出，未污染用户数据。
- 步骤 4 后重新构建了 exe（13.06 MB）与 installer（exe 7,077,720 字节 + bin 16,458,719,577 字节），dist/SHA256SUMS.txt 已更新。再次静默安装到 `D:\IndexTTS-Studio-InstallTest`：安装后的 52 项测试全部通过（21.69 秒），安装后的 exe 启动 `/api/v1/health` OK 并能正常关闭；卸载后 data 保留，随后清除了测试目录。安装后的 webui.py 与源码哈希一致；源码真实服务的 Gradio config 已确认含「生成历史」组件。

## 第 5 步：0.1.1 发布补强（2026-12-27 夜）

### 圆环科技部自签名与元数据

- 生成 Code Signing 自签名证书，Subject/Issuer 均为 `CN=圆环科技部, O=圆环科技部, C=CN`，RSA 3072 + SHA-256，指纹 `8FD87AF5FF0CDF35E1383A3FCBF457E307E45AEF`，有效期至 2029-12-27。说明见 `packaging/signing/README.md`。
- 公钥证书 `packaging/signing/yuanhuan-code-signing.cer` 和指纹锚点 `cert-thumbprint.txt` 进仓库；私钥只在 `Cert:\CurrentUser\My\<指纹>`，另有 gitignore 的 `dev-artifacts/signing-backup/` 加密备份。
- `packaging/sign_release.ps1` 用 Windows SDK 的 x64 signtool 给文件签名，并按证书指纹核对签署人。`packaging/build.ps1` 重建启动器后自动调用；`-SkipSign` 可在没有证书的机器跳签。
- `packaging/build_installer.ps1` 通过 ISCC 的 `/DSignTool` + `/S` 传入签名命令；`installer.iss` 的 `#ifdef SignTool` 块设置 `SignTool` 与 `SignedUninstaller=yes`，所以 Setup exe、安装出的 unins000.exe、启动器 exe 都由同一张圆环科技部证书签名。
- 文件元数据同步：version_info 的 CompanyName/LegalCopyright/Comments、安装器的 AppPublisher/VersionInfoCompany/VersionInfoCopyright；版本 0.1.0 → 0.1.1。
- **信任边界**：这是自签名，不是公共 CA 证书。本机 `Get-AuthenticodeSignature` 的 Status 是 `UnknownError`（证书链最终根不受信任），SignerCertificate 的 Subject/Thumbprint 正确；并未把自签根自动导入系统信任库。其他电脑仍可能显示“未知发布者”/SmartScreen 提示。要对公众消除提示，仍需购买 OV/EV 证书或有资格要求的微软 Trusted Signing。本次签名未加公共 RFC3161 时间戳。

### 安装包压缩与安全精简

- `Compression=none` → `Compression=zip/1`（保留 `DiskSpanning=yes`、`DiskSliceSize=max`，大 payload 仍用 exe + `-1.bin` 两个文件一起分发）。
- `.venv` 的 `[Files]` 增加了 `Excludes: "*.lib,*.h,*.hpp,*.pdb"`：剔除 torch 等包里的 C++ 链接库和头文件（约 2.7GB），只影响安装包内容，不改源码 `.venv`。torch 的 `dnnl.lib` 等只在 C++ 编译链接时用，Python 运行不需要；已用安装态真实推理复验。
- 实测：源码 `.venv` 8.31GB → 安装后约 5.58GB；旧安装约 15.34GB/50,388 文件 → 新安装约 12.6GB/40,938 文件；旧安装包 15.33GB → 新约 9.67GB（约 -37%），压缩构建约 8.2 分钟。`dist/SHA256SUMS.txt` 已换为 0.1.1 的 exe/bin/启动器三项。

### 真实模型端到端与音频回归

- 新增 `tests/studio/test_real_model_e2e.py` 和 `scripts/test_real_model.cmd`，默认 skip，不拖慢原 CPU 测试。
- 测试会真实子进程启动 `webui.py --host 127.0.0.1 --port <空闲端口>`，用独立 `INDEXTTS_STUDIO_DATA`，等 `/api/v1/health` ready；再走 multipart 上传 `examples\voice_03.wav`，调用 `/api/v1/tts`（中文、same emotion、WAV）和 `/api/v1/jobs` 异步任务，校验返回头、保存文件、history/stats、状态与音频可取。
- 音频回归门槛：RIFF/WAVE、单声道、16-bit、22050Hz；时长 0.8–25s；RMS > -45 dBFS；峰值 > -20 dBFS；活动帧比例 ≥ 0.15；削波比例 < 2%；DC 偏移 < 0.05。它验证音频是真实、非静音、格式正确的语音信号，**不是主观音质或听感评测**。
- 路径要点：wetext 的 FST C++ 加载不认中文路径；测试 fixture 必须用 ASCII junction `D:\IndexTTS` 作为 cwd，**并且用 junction 下的 `.venv\Scripts\python.exe`** 启动，不能用 `D:\AI工具\...` 下的 sys.executable，否则 FST 仍从 `__file__` 的中文路径打开而报错。
- 验收实测（RTX 4060 Laptop 8GB，cuda:0，low_vram）：同步 3.39s 音频，RMS -14.27 dBFS、活动帧 100%、削波 0.004%；异步 1.556s 音频。安装态用同样的两条测试通过（同步 3.39s、异步 1.637s 音频；结果因随机采样每次略有差异，所以用宽松门槛）。
- 最新输出：源码态 `2 passed in 53.91s`；安装态 `2 passed in 47.69s`。报告落在 `dev-artifacts/real-model-e2e-0.1.1.json` 与 `real-model-e2e-installed-0.1.1.json`。

### 单 ZIP 分发

- `dist\IndexTTS-Studio-Setup-0.1.1-Windows-x64.zip`：7-Zip ZIP64（Deflate level1）单文件交付；含安装器 exe、-1.bin、README、内层 SHA256SUMS 与公钥证书。`7za t` 通过 + Windows tar 可列 + 全量解压后两文件 SHA-256 与原件一致。
- 不能把 9.67GB payload 合成单个可执行 exe：实测 Windows 拒绝加载 >4GB PE（“不是有效的 Win32 应用程序”），signtool 对 ≥4GB PE 报 0x80070057；6.76GB 权重抽样约 93% 压缩率，压不到 4GB 以下。ZIP 本身无 Authenticode，只作为容器和哈希校验。

### 界面收尾

- 隐藏 Gradio 5.45 页脚残留（“通过 API 使用 · 使用 Gradio 构建”）：`studio-ui.css` 用 `gradio-app:has(#studio-settings-button) footer { display:none !important }`。顶栏本来就有 API 文档/API 管理/设置，底部不再重复。
- `studio-ui.js` 仍通过隐藏的 `footer button.settings` 打开 Gradio 的主题/语言面板；CSS 隐藏不影响程序化 click。静态测试覆盖此接线。

### VMware 清洁环境：已尝试，登录受阻

- 找到 VMware Workstation 17.0.0（`D:\VM虚拟机\vmrun.exe`）及 `D:\Backup\Documents\Virtual Machines\Windows 10 x64`（suspended，33.09GB）。为不动原机，`vmrun clone` 到 `D:\IndexTTS-VM-Test` 后 `vmrun start ... nogui`，`checkToolsState` 返回 `installed`，`getGuestIPAddress` 得到 192.168.127.128。
- 但 `vmrun` guest 命令要求凭据：匿名操作被拒，空密码不受支持；没有可用的克隆机登录凭据，因此**没有在 VM 内运行安装包**。克隆机已 `vmrun stop ... hard` 并删除了本次克隆目录，原机未动。
- 因此本轮只做了同机全新安装目录的验证，不能声称已在第二台干净 Windows 上验证。硬件上 VMware 虚拟显卡通常也没有 CUDA，VM 本来最多只能验证安装/启动外壳，TTS 真推理仍看宿主机结果。

### 0.1.1 验证与遗留

- 源码目录 CPU 测试：55 passed, 2 skipped（skip 的两个是真实模型测试，需 `scripts\test_real_model.cmd`）。
- 安装态测试/自检/真实模型验收：见最终交付报告 `docs/studio/archive/0.1.1交付报告.md` 与 `dev-artifacts/`。
- 遗留：未取得公共可信签名；未在 VMware 内安装（登录受阻）；未做主观盲听音质评分；CUDA 仍然只在 RTX 4060 Laptop 8GB 上验证。

## 2026-12-28：安全、并发与清理修复（源码态；未重打包）

- `webui.py` 的 `--host` 默认从 0.0.0.0 改为 127.0.0.1，并对非回环 host 在启动前 `parser.error`；更正 API 内置文档与 `接口文档.md` 中“用 API Key 即可安全开放局域网”的错误建议。管理写接口新增 Origin / Sec-Fetch-Site 校验，拒绝恶意网页从本机浏览器发起的跨站 POST。
- `studio/runtime.py`：统一 `GENERATION_LOCK` 与 `inference_slot(tts, progress)`；WebUI 在拿到槽后才写 `tts.gr_progress`，同步 API 和异步任务也复用同一上下文管理器。
- `JobQueue(on_discard=...)`：取消排队任务和 close 取消的排队任务都立即删除上传工作目录；注册 API 时清扫上次进程遗留的 `data/jobs/req_*`。
- 两端点共用的参数范围约束（`top_k` 0–100、`num_beams` 1–10、`temperature` 0.1–2.0、`length_penalty` -2–2、`repetition_penalty` 0.1–20，token 上限来自 `tts.cfg.gpt`）；上传音频最多 8 个、总量 100MB。
- `demo.queue(status_update_rate="auto", max_size=20)` 替换误用的位置参数 `queue(20)`。
- 源码态 CPU：**62 passed, 2 skipped**（7.40s）。真实模型验收：**2 passed in 50.93s**（同步 3.506s 音频、异步 1.591s 音频）。新增测试分布在 `test_api.py`、`test_api_step4.py`、`test_jobs.py`、`test_runtime.py`、`test_static_wiring.py`。**安装包/启动器 exe 尚未重打，安装态仍是旧代码。**

## 便携整包交付（2026-12-28 下午）

- 用户要求旧安装器/旧 ZIP/旧测试安装目录全部删除，只交付一个整软件便携 ZIP。
- 新增 `start-portable.cmd`：先 `runtime\python\python.exe scripts\finalize_install.py` 重定位 `.venv\pyvenv.cfg`（Windows venv 记录绝对 home），再 `start "" "IndexTTS 2.5.exe"`；`start-webui.cmd` 也加了自动 finalize。
- 从已验证的 0.1.1 安装态（slim .venv 5.58GB）覆盖提交 `7772d20` 最新源码/文档，删除 data/unins/.pytest_cache/__pycache__；加 README-FIRST 与 SHA256SUMS 清单。
- 产出 `dist\IndexTTS-Studio-0.1.1-Portable-Windows-x64.zip`：10,279,579,128 字节，SHA-256 `1bc40e7dd5cb67b4480fcf625e7b9cf14bde0bf00c21def6874104a573b0726a`，ZIP64，34,629 文件/4,406 目录。
- 验证：7za t 全过；解压到带空格的新路径后 `start-portable.cmd` 成功把 venv home 改到新路径，health OK，真实 TTS 返回 3.78s WAV；解压态 CPU 62 passed /2 skipped，env_check 通过，真实模型 e2e 2 passed in 48.30s；SHA256SUMS 逐文件校验 34627 entries, 0 missing, 0 mismatch。
- 旧的 0.1.0/0.1.1 安装器 exe+bin、旧安装器 ZIP、D:\IndexTTS-Studio-0.1.1-Portable staging 与 D:\IndexTTS Portable Test 均已删除；当前 dist 只保留便携 ZIP 与 SHA256SUMS.txt。

## 2026-12-28 后续：限流边界修复与 Studio CI（源码态，尚未重打包）

- `studio/api.py`：只有 `_check_key` 验证通过的 Key 才会写入本次请求的限流身份（`request.state.studio_rate_actor`）。默认未开启鉴权时，限流只按来源 IP；不能再靠每次换一个伪造的 `X-API-Key` 获得新桶。每次限流检查还会清理过期的 deque，避免长期运行时 `_RATE_HITS` 不断增长。
- `tests/studio/test_api_step4.py`：新增 3 条回归测试（未鉴权时伪造 Key 头仍按 IP 共桶、不同已验证 Key 分桶、过期限流桶被清理），CPU 套件从 62 项增至 65 项。
- 新增 `.github/workflows/studio-ci.yml`：Windows 上的 Studio CPU 测试，触发 `push` 的 `main` / `studio` 分支、`pull_request` 与手动运行；使用 GitHub runner 可用的 Python 3.11.9、`uv run --extra test --extra webui pytest tests/studio -q`（首次运行发现 setup-python 无 Windows 3.11.13，已从 3.11.13 调整到 3.11.9）。真实模型 E2E 仍保持默认 skip，不进入普通 CI。
- `tests/studio/test_launcher.py`：`find_root` 测试不再依赖本机未入库的 `.venv`，改为在临时目录构造迷你 checkout，使干净 CI 检出也能通过。
- 源码态结果：**65 passed, 2 skipped**；干净 git worktree（不含 `.venv`、`runtime/`、`checkpoints/`）同样 **65 passed, 2 skipped**。
- GitHub Actions 已实际通过：Studio CI / Studio Windows CPU tests 运行 [52237221769](https://github.com/shuming-lsz/index-tts-studio/actions/runs/52237221769)（提交 `6cb6d40`）成功，runner 日志为 **65 passed, 2 skipped, 4 warnings in 32.48s**。首次运行 52237094710 因 setup-python 找不到 Windows 的 3.11.13 而失败，已改为 3.11.9。
- 旧 0.1.1 ZIP 未包含这次限流修复与 CI 文件；已由下节 0.1.2 重打并替代，旧 ZIP 已删除。

## 2026-12-28 0.1.2 便携包重打

- 版本升级：`studio/__init__.py`、`packaging/version_info.txt`、`packaging/installer.iss` 与测试同步到 `0.1.2`；`IndexTTS 2.5.exe` 用 `packaging/build.ps1`（PyInstaller 6.22.3）重新构建、由同一张圆环科技部自签名证书签名，FileVersion/ProductVersion = 0.1.2。
- 底包：解压 0.1.1 Portable 的完整 runtime、模型与 slim `.venv`；目录改为 `IndexTTS-Studio-0.1.2-Portable`；覆盖当前 `studio` 源码（含 0.1.2 版本提交 `f4831ed`、限流修复、CI、`README-FIRST.txt` 与文档）；不重新下载或改动模型。
- 暂存目录验证：`env_check.py` 通过；20 个模型文件 SHA-256 通过；`pytest tests\studio -q` = 65 passed, 2 skipped（24.13s）；`start-portable.cmd` 从暂存目录启动后 health ok（cuda:0、low_vram=true），同步 TTS HTTP 200，5.216 秒 WAV，约 6.3 秒；`scripts\test_real_model.cmd` = 2 passed in 42.54s（同步 3.506s 音频、异步 1.556s 音频）。
- 交付：`dist\IndexTTS-Studio-0.1.2-Portable-Windows-x64.zip`；ZIP 大小与 SHA-256 见 `dist\SHA256SUMS.txt`。旧的 0.1.1 ZIP 已作废并删除，其记录保留在上面历史节。
- 最终 ZIP 实测：10,279,642,774 字节（9.574 GiB）；SHA-256 `afb2f5fd5744e4aa13579f7f8b217aafd405e10d92ccd37d0f891c18663abe7a`；`7z t` = Everything is Ok（34,644 文件 / 4,410 目录）；全量解压到带空格新路径 `D:\IndexTTS Portable Test 0.1.2` 后，包内 SHA256SUMS 34642 条 checked，0 missing，0 mismatch；`env_check.py` 通过；`pytest tests\studio -q` = 65 passed, 2 skipped（16.32s）；`start-portable.cmd` 把 `.venv/pyvenv.cfg` 的 home 改到解压路径且 health ok；同步 TTS HTTP 200、4.423 秒 WAV（6.52s）；`scripts\test_real_model.cmd` = 2 passed in 43.00s（同步 3.425s、异步 1.509s）。验证后已删除 staging 与测试解压目录。

## 2026-12-28 固定音质评测（0.1.2 之后）

- 新增 `evals/quality/cases.jsonl`（24 条，ZH 11 / EN 6 / JA 3 / ES 2 / AR 2；official、数字、多音字、情绪向量、情感参考、语速、跨语言等）与 `scripts/eval_quality.py`（generate: 调本地 `/api/v1/tts` 并保存音频/耗时；score: Whisper small 的 CER/WER、WavLM 说话人相似度、音频健康指标、盲听随机编号与 `ratings.csv`）。评测产物目录 `evals/quality/runs/` 不提交。
- 0.1.2 自动基线已归档：`evals/quality/baselines/0.1.2/`（README + summary/report/scores/manifest）。24/24 生成成功；自动指标平均文本错误率 8.06%（zhconv 繁转简后）、平均 WavLM 说话人相似度 0.8908；无音频健康告警；6 条 ASR >10% 告警中 en_numbers/en_names 主要是数字格式被 WER 误计，人工复核见下。
- 新增 `tests/studio/test_quality_eval.py` 4 条快速单测；评测后 CPU 套件 = **69 passed, 2 skipped**。中文繁简归一额外依赖 `zhconv==1.4.3`（见 `evals/quality/requirements.txt`，只在评分时需要）。
- 人工盲听已完成（24/24，1–5 分）：清晰度 4.58、自然度 4.17、音色相似度 4.00、情绪贴合 4.12、稳定性 4.50，五维总平均 **4.27/5**（逐条均分 3.6–5.0）。原件/结论见 `baselines/0.1.2/human_ratings.csv`、`human_blind_report.md`、`human_summary.json`。
- 人工复核：自动告警中 en_numbers/en_names/zh_official_04 为纯格式/同音误报；真实问题集中在高权重情感向量或情感参考导致的音高漂移（007/020/024 等，音色相似度下降）、句尾留白不足（003/016/020/023）、跨语种 happy 起伏偏弱（002/013）、004 的“手”和 015 的“气”声调偏移。
- 仍待做：每条多采样（≥3）与 API seed 参数；把人工发现转为可复现硬门槛，再做下一轮修复。

## 2026-12-28 盲听后候选修复（源码态，尚未重打包）

- 句尾安全留白（`indextts/utils/common.py` + `indextts/infer_v2_5.py`）：新增 `TAIL_SILENCE_MS=120` 和 `append_tail_silence()`，在 `fade_out_tail` 后给 2.5 的最终成品追加 120ms 数字静音；低显存长文本分支只对最终拼接结果补一次，不给中间分段重复补。`infer`/`infer_generator` 可传 `tail_silence_ms=` 覆盖/关闭，流式路径未改行为。
- 24 条同用例重生成复验（`evals/quality/runs/tailfix-0.1.2/`，24/24 ok）：用 -45 dBFS 阈值测得的尾部静音由旧基线平均 119.5ms/最低 3.9ms 变为平均 242.8ms/最低 123.4ms；24 条全部 ≥120ms；无静音、削波等音频健康告警。随机采样导致正文时长略有波动，120ms 缓冲是唯一有意改变。
- 强情感音色漂移的本轮处理是 UI/文档护栏（非模型级修复）：WebUI 的情感参考与向量面板显示“0.65 以内起步、0.7 以上可能改变音高/音色”提示（5 个 locale 有翻译），API 文档页与 `接口文档.md` 同步。没有硬裁权重，也没有实现 F0 锚定；高权重下模型仍可能漂移，跨语种 happy 韵律弱和自动 WER 数字归一也仍待处理。
- 新增 `tests/studio/test_tail_silence.py` 3 条和 `test_static_wiring.py` 1 条提示断言；当前源码测试 **73 passed, 2 skipped**。未 bump 到 0.1.3、未重打 ZIP（现有 0.1.2 便携包不含本节修复，等候选修复验证通过再决定发版）。

### 句尾修复人工确认 + 情感强度 A/B（2026-12-28 晚）

- 句尾人工试听确认：003/016/020/023 四条全部通过，120ms 留白“不突兀、不拖沓、无截断或破音”。确认原件归档 `evals/quality/baselines/0.1.2/tailfix_confirmation.md`。`TAIL_SILENCE_MS=120` 可保留。
- 强情感 A/B：见 `evals/quality/experiments/emotion_guard_0.1.3/README.md`、`cases.jsonl`、`emotion_ab_summary.json`；3 个问题样本 × 3 档强度 × 3 次采样。初步：007 happy 0.8→0.45 时 WavLM 相似度 0.835→0.883、F0 漂移 +13.9→+7.8st，方向一致；020 melancholic 0.8→0.6 时 0.828→0.849、F0 -7.7→-5.0st，0.6 为折中候选；024 情感参考 alpha 0.8→0.65 指标基本不动，0.5 虽把 F0 降到 -4.9st 但 WavLM 降到 0.800，**降权不能确认解决**。
- A/B 结论：不要做全局硬上限（001/008/012 高强度但评分好）；n=3 波动较大（WavLM 范围可差约 0.09–0.10），需要把候选强度交给真人再听情感是否够；024 需模型层 F0/说话人锚定或明确提示避开跨音域组合。人工 A/B 结果出来后按 0.1.3 发版（见下节）。

## 0.1.3 定稿与便携包（2026-12-28 晚）

- 人工 A/B 盲听结果：第1组（007 JA happy）最佳 **A = happy 0.45**，评分 5/4/5；第2组（020 ES melancholic）最佳 **C = melancholic 0.60**，4/4/4；第3组（024 ZH 情感参考）最佳折中 **C = alpha 0.65**，3/4/4。原件 `evals/quality/experiments/emotion_guard_0.1.3/human_ab_report.md`、`human_ab_ratings.csv`。
- 采纳：默认 `emo_alpha=0.65` 不改，不做全局硬上限；向量易漂移时把权重降到约 0.45–0.60 再听；跨性别/跨音域时尽量选同性别或音域相近的情感参考。UI 五语种提示/API 文档/使用说明同步补这条。024 的跨音域 F0 牵引是已知局限，模型层锚定留待后续。
- 版本：`studio.__version__`、`version_info.txt`、`installer.iss`、`build_installer.ps1` 和版本断言到 0.1.3；`IndexTTS 2.5.exe` 重新构建/签名，FileVersion=ProductVersion=0.1.3。
- 暂存包：以 0.1.2 便携包为底座，覆盖 `0bb7658` 之后源码并补 `.venv` 的 `zhconv`。env_check 通过；20 个模型文件 SHA256 通过；73 passed, 2 skipped；start-portable health ok、UI/文档新提示出现、同步 TTS 4.87s WAV；真实模型 E2E 2 passed in 40.27s（同步 3.510s、异步 1.676s）。
- 最终 ZIP：`dist\IndexTTS-Studio-0.1.3-Portable-Windows-x64.zip`，**10,279,922,739 字节**，SHA-256 `50994934b7519c56c3ecda816a8ccfecb2ba188cca45a9c97c1d8d32449ca932`，`7z t` Everything is Ok（34,678 文件 / 4,419 目录）。全量解压到带空格新路径 `D:\IndexTTS Portable Test 0.1.3` 后包内 SHA256SUMS 34,676 条 0 missing / 0 mismatch，env_check 通过，pytest 73 passed / 2 skipped（19.87s），start-portable 重定位 home 成功并 health ok，TTS HTTP 200 返回 5.66s WAV。旧 0.1.2 ZIP 已删除。


## 0.1.3 发布后收尾（2026-12-28）

- 新增唯一当前状态页 `docs/studio/CURRENT.md`；0.1.1/0.1.2 交付文档用 `git mv` 移入 `docs/studio/archive/` 并修正链接。README、使用说明统一指向 CURRENT。
- 新增干净电脑验收工具 `scripts/clean_machine_acceptance.py` / `.cmd`：检查 0.1.3 版本、ZIP 大小/SHA-256、包内 34,676 条 SHA256SUMS、env_check、20 个模型哈希、pytest、真实模型 E2E，并把 JSON/Markdown/日志写桌面。指南 `docs/studio/CLEAN_MACHINE_ACCEPTANCE.md`；桌面副本 `C:\Users\Administrator\Desktop\IndexTTS 0.1.3 干净电脑验收工具`。
- 脚本自身验证：在源码目录以 `--zip dist\...zip --skip-manifest` 实跑，ZIP 哈希/环境/模型/73 passed/真实 E2E 全部 PASS；SHA256SUMS 逻辑另做通过/篡改双例。真正另一台干净电脑尚未验收，脚本也不启动 GUI，需按报告人工清单确认。
- 新增 `docs/studio/LICENSE_AND_VOICE_NOTES.md`：中英文营收门槛差异、商业许可、保留许可/修改声明、禁止用途、声音授权提醒；不是律师意见，也未做完整第三方 NOTICE 审计。确认 0.1.3 ZIP 内有根 LICENSE/LICENSE_ZH.txt/DISCLAIMER 和 checkpoints\LICENSE。
- 0.1.3 ZIP 与哈希不变（本收尾的文档/验收工具是仓库和桌面补充，不在原 ZIP 中）。
- 发布下载：GitHub Release 正文、README、CURRENT、0.1.3 说明加入用户提供的百度网盘链接（提取码 1234）。曾完成六卷拆分并校验拼回哈希，但实测 GitHub 单连接上传仅约 0.16MB/s（39 分钟 23%），已取消并删除未完成附件与临时资产；改走网盘。
- GitHub 首页：原上游 IndexTTS README 用 `git mv` 保留为根 `README_UPSTREAM.md`；根 `README.md` 改为 Studio 0.1.3 入口（状态/哈希、功能、快速开始、验证、许可与上游链接），避免访客误以为这是官方 IndexTTS 的 README。`docs/README_*.md` 的 English 链接同步指向 `README_UPSTREAM.md`。
- README 首页重写为详细功能型：居中 logo/徽章、主界面截图 `docs/studio/images/studio-main.png`、功能与 API 表、系统要求、下载步骤、评测与文档地图；不改变 0.1.3 ZIP。


## 0.1.4 定稿与便携包（2026-12-28）

- 版本：`studio.__version__`、`version_info.txt`、`installer.iss`、`build_installer.ps1`、版本断言与验收脚本改为 0.1.4；`IndexTTS 2.5.exe` 用 PyInstaller 重构建并重签，FileVersion=ProductVersion=0.1.4。
- 更新：seed、峰值归一化/静音裁剪、字幕 SRT、原生文件夹选择、多版本对比、快速示例/历史下拉滚动锚定、设置/输出/情感浮层、内嵌 API 管理标签页与管理台输出设置同步、任务状态持久化、主题同步与浅色灰色配色、设置弹窗收紧。
- 暂存包：以 0.1.3 便携 ZIP 为底座，改名 0.1.4 后覆盖当前源码/文档/测试并放入 0.1.4 exe；未改模型和 runtime，未加入验收脚本（仍在仓库）。便携 `.venv` 内测试 116 passed, 2 skipped。
- 最终 ZIP：`dist\IndexTTS-Studio-0.1.4-Portable-Windows-x64.zip`，**10,302,931,939 字节**，SHA-256 `ed1981663ed9ae2af13dd6da667e83bdf0573dc1459484b059f6f57ee14ae3b4`；`7z t` Everything is Ok（34,860 文件 / 4,438 目录），包内 `SHA256SUMS.txt` 34,858 条 0 missing / 0 mismatch。旧 0.1.3 ZIP 与旧 SHA 清单移到 `dev-artifacts/backups/`。

## 0.1.4 发布同步（2026-12-29）

- 0.1.4 上传百度网盘：https://pan.baidu.com/s/1Je2l61ttMEiOjwwAvKS8Tw?pwd=1234 （提取码 1234）。README、CURRENT、0.1.4 便携版说明已写入新链接、大小 **10,302,931,939 字节** 与 SHA-256 `ed1981663ed9ae2af13dd6da667e83bdf0573dc1459484b059f6f57ee14ae3b4`。
- 0.1.3 便携说明移入 `docs/studio/archive/0.1.3便携版说明.md` 并加历史横幅、修正旧归档链接；README 文档地图改指 0.1.4 说明。
- 发布前复验：`Get-FileHash` 与 `dist/SHA256SUMS.txt` 一致；`7z t` Everything is Ok（34,860 文件 / 4,438 目录，README 原 4,437 已修正）；源码 `pytest tests/studio -q` = 116 passed, 2 skipped；六张 README 图例用 0.1.4 水印重新生成。
