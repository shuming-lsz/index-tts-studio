# IndexTTS Studio 开发说明

本仓库是在上游 [index-tts](https://github.com/index-tts/index-tts) 之上维护的本地分支，分支名 `studio`。
基线：`d9e41aa`（上游 main）；本地定制从 `ade7463` 开始；重构在 `9ed349d`。

## 目录结构

```
webui.py                  入口（上游文件，Studio 的必要接入修改保留在这里）
studio/
  api.py                  REST API + API 管理台
  voice.py                音色素材库、参考音频启发式评分
  output.py               输出格式、输出目录设置、ffmpeg 查找
  paths.py                数据目录的唯一来源
  ui/studio-ui.js|css     工作台界面定制
packaging/
  tts_window.py           原生窗口启动器（被冻结进 exe，必须自包含）
  build.ps1               可复现的 PyInstaller 构建脚本
  version_info.txt        exe 版本资源（0.1.0）
  app.ico / app-icon.png  图标
docs/studio/              使用说明、接口文档、本文档
scripts/
  test.cmd                一键测试入口
  dev_server.py           控制台模式启动器（start-webui.cmd 调用，同样自动找路径/端口）
tests/studio/             不加载模型的自动化测试
data/                     ★ 运行数据（gitignore）
  studio-settings.json   输出设置
  api-keys.json          API Key（明文，仅本机）
  outputs/               输出、预设、临时文件
  logs/                  launcher.log、webui-window.log
  webview2/              WebView2 配置/缓存/主题本地状态
runtime/bin/ffmpeg.exe     ★ 随附 ffmpeg（gitignore，148 MB）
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
cd D:\AI工具\index-tts
# 一键测试（不加载模型、不占显存；FastAPI TestClient + FakeTTS）
scripts\test.cmd

# 控制台模式（自动找目录/ASCII 工作目录/端口，自动开浏览器）
start-webui.cmd

# 手动启动：必须走 ASCII Junction 路径，否则 wetext 会在中文路径上报错
cd /d D:\IndexTTS
.venv\Scripts\python.exe -u webui.py --host 127.0.0.1 --port 7860

# 重打启动器 exe（需要 packaging\.buildenv；产物覆盖根目录 IndexTTS 2.5.exe）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

测试依赖 pytest 9（已装在 `.venv`；`requirements-dev.txt` 有记录）：`uv pip install --python .venv\Scripts\python.exe pytest`。

## 测试范围（tests/studio，34 项）

- `test_paths.py`：数据目录默认值、环境变量覆盖、目录创建。
- `test_output.py`：设置读写、相对目录解析、唯一文件名、WAV 导出、ffmpeg 查找顺序。
- `test_api.py`：健康检查、鉴权、API Key 管理（仅本机）、TTS 参数校验与成功路径（FakeTTS）、向量解析、输出设置。
- `test_voice.py`：素材入库、去重、排序、删除（合成音频实际跑启发式分析）。
- `test_launcher.py`：find_root、data 目录对齐、忙端口自动跳过、health 探针、已有实例识别、源码静态检查。
- `test_static_wiring.py`：webui 接入编译检查、UI 资源位置。

全部使用 `tmp_path`，不会往真实 `data/` 写东西。

## 进度

- [x] 第 1 步：`studio/` 包、数据目录、git 基线（`ade7463`）、测试。
- [x] 第 2 步：启动器加固 + 路径独立 + 随附 ffmpeg + exe 版本信息 + 构建脚本。
- [ ] 第 3 步：安装包 / 模型下载 / 卸载。
- [ ] 第 4 步：异步任务 API、批量与历史、Key 哈希、限流。
