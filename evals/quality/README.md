# IndexTTS Studio 固定音质评测

这个目录把“音质好不好”拆成两件事：先用可重复的自动代理指标筛选明显问题，再由真人盲听判断自然度和音色相似度。自动指标不能替代听感。

## 内容

- `cases.jsonl`：24 条固定用例（ZH 11、EN 6、JA 3、ES 2、AR 2），含官方示例与新增覆盖：数字、人名、多音字、长句、语速、8 维情感、情感参考音频、跨语言参考。
- `../../scripts/eval_quality.py`：生成与评分脚本。生成结果和模型缓存不提交 Git（`runs/` 已忽略）。

## 跑一轮

先启动本地 Studio（`http://127.0.0.1:7860`，窗口或 `start-portable.cmd` / `start-webui.cmd` 均可），确认 `/api/v1/health` 为 ok，然后在仓库根目录：

```powershell
.venv\Scripts\python.exe scripts\eval_quality.py generate --run baseline-0.1.2
.venv\Scripts\python.exe scripts\eval_quality.py score baseline-0.1.2
```

评分前先装一个用于中文繁简归一的轻量包（避免 Whisper 输出繁体导致的虚假错字）：

```powershell
uv pip install --python .venv\Scripts\python.exe -r evals\quality\requirements.txt
```

`score` 默认在 CPU 上跑 Whisper `small`（ASR）和 `microsoft/wavlm-base-plus-sv`（说话人相似度），首次会下载约 0.9GB 模型；8GB 显卡仍由 TTS 服务占用，所以评分不抢显存。只要生成阶段即可用 `--skip-asr --skip-speaker` 跳过评分。可用 `--ids zh_numbers,en_numbers` 先跑少量用例。若手动从源码起服务，务必设置 `PYTHONUTF8=1`，否则阿拉伯语/带倒问号的西语会在模型打印文本时遇到 GBK `UnicodeEncodeError`；`start-webui.cmd` / `start-portable.cmd` 已设置。

## 输出（`evals/quality/runs/<run>/`）

- `manifest.json`：所用用例、健康状态、Git 提交、模型版本、每条的 HTTP 耗时与文件。
- `audio/<id>.wav`：生成结果。
- `scores.json` / `summary.json` / `report.md`：自动指标明细、分语种汇总与 Markdown 表。
- `ratings.csv`：真人评分空表（清晰度、自然度、音色相似度、情绪准确度、稳定性各 1–5）。
- `blind/*.wav` + `blind_key.json`：把成功输出按随机化后的数字文件名复制出来；听音的人先不要打开 `blind_key.json`。

## 自动指标口径与边界

- `CER`：中文、日文按字符算编辑距离 / 参考字符数；`WER`：英文、西班牙文、阿拉伯文按单词算。会归一化大小写、全半角、常见标点、拉丁重音和阿拉伯附加符号。
- 数字、人名、大小写/空格等写法差异会影响 ASR 字面指标。报告里 error rate > 10% 的会列为待复核，它们不是直接判死刑。
- 说话人相似度是 WavLM 嵌入的余弦值，越高越像，阈值需要结合本机基线；它不衡量情绪、节奏或音质自然度。
- 当前 Studio API 支持随机种子。评测脚本固定用例的文本、参考音频、情感与采样参数，请求中省略种子，因此重复运行时输出可能有差异。比较模型或参数时，可对同一条跑至少 3 次，记录均值和方差。
- 0.1.2 基线已同时完成自动指标与 24 条人工盲听（五维总平均 4.27/5）。没有人工修订的自动指标仍然不能单独当作音质通过。

## 当前基线

- 0.1.2 首轮自动基线已归档在 `baselines/0.1.2/`：24/24 生成成功，平均文本错误率 8.06%，平均说话人相似度 0.8908，无音频健康告警；6 条 ASR 告警中至少 en_numbers、en_names 是数字写法造成的指标误报。
- 音频在 `runs/baseline-0.1.2/`（本机、不进 Git）。人工盲听已完成，结果归档在 `baselines/0.1.2/human_ratings.csv`、`human_blind_report.md`、`human_summary.json`：五维总平均 **4.27/5**（清晰度 4.58、自然度 4.17、音色相似度 4.00、情绪贴合 4.12、稳定性 4.50）。

## 基线后怎么判

1. 先看技术健康：24/24 生成成功，无静音、无严重削波，时长在合理范围。
2. 看 `report.md` 里分语种平均 CER/WER 和最差样例，对高 error rate 的条目回听确认是 ASR 的写法问题还是模型真念错。
3. 按 `blind/*.wav` 做盲听，填 `ratings.csv`；再对照 `blind_key.json` 找失败类型。
4. 将本轮结果连同参数、模型版本和 Git commit 一起作为下一次改动的比较基线。当前没有人为设定的硬门槛，先用基线决定可接受范围。
