# IndexTTS Studio 开发说明

本仓库是在上游 [index-tts](https://github.com/index-tts/index-tts) 之上维护的本地分支，分支名 `studio`。
基线：`d9e41aa`（上游 main）；本地定制从 `ade7463` 开始。

## 目录结构

```
webui.py                  入口（上游文件，Studio 的必要接入修改保留在这里）
studio/
  api.py                  REST API + API 管理台（原 studio_api.py）
  voice.py                音色素材库、参考音频启发式评分（原 studio_voice.py）
  output.py               输出格式、输出目录设置（原 studio_output.py）
  paths.py                数据目录的唯一来源
  ui/studio-ui.js|css     工作台界面定制
packaging/                原生窗口启动器源码与图标（第 2 步会重做/重打包）
docs/studio/              使用说明、接口文档、本文档
scripts/                  开发/测试脚本
tests/studio/             不加载模型的独立自动化测试
data/                     ★ 运行数据（gitignore）：设置、API Key、音色档案、输出、临时文件
logs/                     ★ 运行日志（gitignore）
dev-artifacts/            ★ 本地归档（gitignore）：旧截图、旧备份、一次性脚本
```

## 数据目录

- 默认 `data/`，即 `<项目目录>/data`；设置环境变量 `INDEXTTS_STUDIO_DATA` 可以整体改到别处（相对路径相对项目目录）。
- `studio/paths.py` 是唯一入口，不要在业务代码里再拼 `current_dir / "outputs"`。
- 当前布局：`data/studio-settings.json`、`data/api-keys.json`、`data/outputs/`、`data/outputs/presets/<档案>/`、`data/outputs/api_tmp/`、`data/outputs/gradio_tmp/`、`data/outputs/tasks/`。
- `default_output_dir` 是相对 data 根目录的路径（默认 `outputs`）；用户填绝对路径时行为不变。
- 上游预设目录默认是 `<repo>/outputs/presets`，在 `webui.py` 导入后通过 `indextts.utils.presets.PRESETS_DIRNAME` 覆盖到 data 目录。预览测试里必须重设这个变量。
- 旧的 `outputs/`、`studio-settings.json`、`api-keys.json` 已实际搬到 `data/`；`logs/` 暂时仍由打包启动器写入，等第 2 步改启动器时一起迁移。

## 常用命令

```powershell
cd D:\AI工具\index-tts
# 一键测试（不加载模型、不占显存；使用 FastAPI TestClient + FakeTTS）
scripts\test.cmd

# 手动启动开发服务（日常用 exe 即可）
.\.venv\Scripts\python.exe webui.py --host 127.0.0.1 --port 7860
```

测试依赖 pytest（`.venv` 内）：`.\.venv\Scripts\python.exe -m pip install pytest`。

## 测试范围（tests/studio）

- `test_paths.py`：数据目录默认值、环境变量覆盖、目录创建。
- `test_output.py`：设置读写、相对目录解析、唯一文件名、WAV 导出。
- `test_api.py`：健康检查、鉴权、API Key 管理（仅本机）、TTS 参数校验与成功路径（FakeTTS）、向量解析、输出设置。
- `test_voice.py`：素材入库、去重、排序、删除（使用合成音频实际跑启发式分析）。

这些测试不会往 `data/` 写东西（统一用 pytest 的 `tmp_path`）。

## 第 1 步完成项 / 后续

- [x] `studio/` 包、数据目录、git 基线（`ade7463`）、测试。
- [ ] 第 2 步：启动器加固 + 路径独立 + 内嵌 ffmpeg + exe 版本信息。
- [ ] 第 3 步：安装包 / 模型下载 / 卸载。
- [ ] 第 4 步：异步任务 API、批量与历史、Key 哈希、限流。
