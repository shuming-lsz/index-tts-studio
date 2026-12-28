
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
OUT.mkdir(parents=True, exist_ok=True)
W = 1400
INK = (33, 28, 62)
MUTED = (91, 86, 112)
PURPLE = (91, 72, 188)
BORDER = (223, 216, 242)
PALE = (241, 237, 252)
WHITE = (255, 255, 255)
TEAL = (17, 123, 120)
AMBER = (168, 98, 23)
PINK = (174, 66, 132)

def F(px, bold=False):
    return ImageFont.truetype(str(Path(r"C:\Windows\Fonts") / ("msyhbd.ttc" if bold else "msyh.ttc")), px)

def base(no, title, subtitle, h):
    im = Image.new("RGB", (W, h), "#FCFBFF")
    d = ImageDraw.Draw(im)
    c1 = (247, 244, 255); c2 = (255, 255, 255)
    for y in range(h):
        t = y / max(1, h - 1)
        col = tuple(round(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
        d.line((0, y, W, y), fill=col)
    d.text((W - 36, 36), "INDEX TTS STUDIO 0.1.3", font=F(16, True), fill=(156, 147, 188), anchor="ra")
    d.rounded_rectangle((38, 30, 98, 90), radius=22, fill=PURPLE)
    d.text((68, 59), no, font=F(26, True), fill=WHITE, anchor="mm")
    d.text((116, 25), title, font=F(47, True), fill=INK)
    d.text((118, 86), subtitle, font=F(23), fill=MUTED)
    d.line((38, h - 12, W - 38, h - 12), fill=(237, 232, 250), width=2)
    return im, d

def check(d, text, font, maxw, where):
    w = d.textlength(text, font=font)
    if w > maxw:
        print("OVERFLOW", where, round(w), ">", maxw, repr(text), flush=True)

def step(d, x, y, w, h, num, title, lines, accent=PURPLE, pale=PALE, body=20):
    d.rounded_rectangle((x, y, x + w, y + h), radius=16, fill=WHITE, outline=BORDER, width=2)
    d.rounded_rectangle((x + 1, y + 16, x + 7, y + h - 16), radius=3, fill=accent)
    d.ellipse((x + 18, y + 18, x + 54, y + 54), fill=pale)
    d.text((x + 36, y + 35), str(num), font=F(18, True), fill=accent, anchor="mm")
    d.text((x + 64, y + 17), title, font=F(27, True), fill=INK)
    check(d, title, F(27, True), w - 78, "title:" + title)
    ty = y + 65
    for ln in lines:
        d.text((x + 20, ty), ln, font=F(body), fill=MUTED)
        check(d, ln, F(body), w - 40, "line:" + ln)
        ty += 28

def arrow(d, x1, x2, y, color=(137, 117, 208)):
    d.line((x1, y, x2 - 10, y), fill=color, width=4)
    d.polygon([(x2, y), (x2 - 13, y - 8), (x2 - 13, y + 8)], fill=color)

def save(im, name):
    path = OUT / name
    im.save(path, optimize=True)
    print("saved", name, im.size, path.stat().st_size)

# 01 生成语音
im, d = base("01", "生成语音", "从一段参考人声，到一条可以试听的成品", 300)
xs = [36, 36 + 310 + 30, 36 + 2 * (310 + 30), 36 + 3 * (310 + 30)]
boxw = 310
contents = [
    ("参考音色", ["拖入 / 录制 5–15 秒", "同一说话人可多段"]),
    ("文本 + 语言", ["ZH · EN · JA · ES · AR", "长文本自动分段"]),
    ("情感 + 参数", ["same · reference · vector", "时长 / 高级参数可调"]),
    ("试听 / 下载", ["WAV · MP3 · FLAC", "历史记录一键复用"]),
]
for i, (title, lines) in enumerate(contents):
    step(d, xs[i], 132, boxw, 138, i + 1, title, lines)
    if i < 3:
        arrow(d, xs[i] + boxw + 4, xs[i + 1] - 4, 201)
save(im, "guide-01-generate.png")

# 02 情感控制
im, d = base("02", "情感控制", "三种入口，一把强度旋钮；音色参考与情感参考分开选", 392)
cw = 420
for i in range(3):
    x = 36 + i * (cw + 24)
    fill = (255, 255, 255)
    d.rounded_rectangle((x, 132, x + cw, 316), radius=16, fill=fill, outline=BORDER, width=2)
    d.rounded_rectangle((x + 1, 132 + 16, x + 7, 316 - 16), radius=3, fill=[PURPLE, TEAL, PINK][i])
titles = ["跟参考相同", "情感参考音频", "8 维情感向量"]
subs = ["沿用参考音色里的说话语气", "用另一段带情绪的声音引导", "每个维度 0–1，可任意组合"]
for i, (x, t, sub) in enumerate(zip([36, 480, 924], titles, subs)):
    d.text((x + 26, 148), t, font=F(29, True), fill=INK)
    d.text((x + 26, 195), sub, font=F(22), fill=MUTED)
    check(d, sub, F(22), cw - 52, "emotion sub")
    if i < 2:
        d.rounded_rectangle((x + 26, 255, x + 142, 290), radius=16, fill=PALE)
        small = ["same", "reference"][i]
        d.text((x + 84, 272), small, font=F(19, True), fill=[PURPLE, TEAL][i], anchor="mm")
# Vector chips card
vx = 924 + 26
emos = ["喜", "怒", "哀", "惧", "厌恶", "低落", "惊喜", "平静"]
colors = [(255, 236, 218), (255, 225, 226), (223, 235, 255), (235, 231, 255), (241, 231, 220), (220, 231, 246), (255, 239, 184), (215, 245, 238)]
for i, (emo, col) in enumerate(zip(emos, colors)):
    r, c = divmod(i, 4)
    x = vx + c * 89
    y = 243 + r * 34
    d.rounded_rectangle((x, y, x + 82, y + 28), radius=10, fill=col)
    d.text((x + 41, y + 14), emo, font=F(18, True), fill=INK, anchor="mm")
d.rounded_rectangle((36, 326, 1364, 375), radius=10, fill=(255, 248, 232), outline=(242, 217, 171), width=2)
d.text((54, 337), "音色提示：强情感可能拉偏音高/音色；跨性别或跨音域，优先选同性别 / 相近音域的情感参考。", font=F(19), fill=AMBER)
check(d, "音色提示：强情感可能拉偏音高/音色；跨性别或跨音域，优先选同性别 / 相近音域的情感参考。", F(19), 1290, "emotion footer")
save(im, "guide-02-emotion.png")

# 03 音色档案
im, d = base("03", "音色档案", "每个声音有自己的素材库：从多段参考里挑一段，再一键复用", 300)
contents = [
    ("上传素材", ["同一说话人的多段音频", "时长 · 评分 · 建议"]),
    ("试听 / 评分", ["启发式推荐分", "仍以实际试听为准"]),
    ("保存档案", ["参考音色 + 情感 / 输出参数", "命名后随时载入"]),
    ("用于生成", ["一键带参数回主界面", "各档案的素材互不干扰"]),
]
for i, (title, lines) in enumerate(contents):
    accent = [PURPLE, TEAL, PINK, AMBER][i]
    pale = [(238,234,255), (223,245,242), (250,231,243), (255,241,223)][i]
    step(d, xs[i], 132, boxw, 138, i + 1, title, lines, accent=accent, pale=pale)
    if i < 3:
        arrow(d, xs[i] + boxw + 4, xs[i + 1] - 4, 201)
save(im, "guide-03-profiles.png")

# 04 桌面体验与数据
im, d = base("04", "桌面体验与数据", "原生窗口 + 本地 WebUI：把 8GB 显存用一个开关管住", 366)
cards = [
    ("原生窗口", ["IndexTTS 2.5.exe", "加载 → 打开 WebUI", "关闭 → 停止服务 / 释放显存"]),
    ("外观与语言", ["浅色 · 深色 · 跟随系统", "中文 / EN / JA / ES / AR", "窄窗口自动上下布局"]),
    ("数据留在本机", ["data\\：设置 · Key · 档案 · 历史 · 输出", "只监听 127.0.0.1", "首次启动自动重定位 .venv"]),
]
for i, (title, lines) in enumerate(cards):
    x = 36 + i * (420 + 24)
    accent = [PURPLE, TEAL, AMBER][i]
    d.rounded_rectangle((x, 132, x + 420, 292), radius=16, fill=WHITE, outline=BORDER, width=2)
    d.rounded_rectangle((x + 1, 148, x + 7, 276), radius=3, fill=accent)
    d.text((x + 24, 148), title, font=F(29, True), fill=INK)
    for j, line in enumerate(lines):
        d.text((x + 24, 196 + j * 27), line, font=F(20), fill=MUTED)
        check(d, line, F(20), 398, "desktop:" + line)
d.text((38, 312), "启动入口：start-portable.cmd（首次重定位） · IndexTTS 2.5.exe（原生） · start-webui.cmd（备用）", font=F(19), fill=MUTED)
check(d, "启动入口：start-portable.cmd（首次重定位） · IndexTTS 2.5.exe（原生） · start-webui.cmd（备用）", F(19), 1324, "desktop footer")
save(im, "guide-04-desktop.png")

# 05 REST API
im, d = base("05", "REST API 与自动化", "随桌面窗口启动的本地 HTTP 服务；同步或异步，由你写程序调用", 382)
def pill(d, x, y, w, h, text, fill, fg, fs=19):
    d.rounded_rectangle((x, y, x + w, y + h), radius=14, fill=fill)
    d.text((x + w // 2, y + h // 2), text, font=F(fs, True), fill=fg, anchor="mm")

def smallbox(d, x, y, w, h, text, fs=21, fill=(249,247,255), outline=BORDER):
    d.rounded_rectangle((x, y, x + w, y + h), radius=12, fill=fill, outline=outline, width=2)
    d.text((x + w // 2, y + h // 2), text, font=F(fs), fill=INK, anchor="mm")
    check(d, text, F(fs), w - 18, "api:" + text)

# sync row
pill(d, 36, 132, 64, 56, "同步", PURPLE, WHITE, 20)
sy = 132
smallbox(d, 116, sy, 245, 56, "POST /api/v1/tts")
arrow(d, 365, 397, 160)
smallbox(d, 401, sy, 310, 56, "本机 API · 127.0.0.1:7860", 20)
arrow(d, 715, 747, 160)
smallbox(d, 751, sy, 290, 56, "生成锁 · IndexTTS 2.5", 20)
arrow(d, 1045, 1077, 160)
smallbox(d, 1081, sy, 283, 56, "200 → WAV / MP3 / FLAC", 20)
# async row
ay = 208
pill(d, 36, ay, 64, 56, "异步", TEAL, WHITE, 20)
smallbox(d, 116, ay, 245, 56, "POST /api/v1/jobs")
arrow(d, 365, 397, 236, TEAL)
smallbox(d, 401, ay, 310, 56, "job 队列 · 最多 8 个", 20)
arrow(d, 715, 747, 236, TEAL)
smallbox(d, 751, ay, 290, 56, "轮询 /api/v1/jobs/{id}", 20)
arrow(d, 1045, 1077, 236, TEAL)
smallbox(d, 1081, ay, 283, 56, "取音频 · 取消任务", 20)
# footer lines
d.text((38, 285), "健康 /api/v1/health   ·   文档 /api/v1/docs   ·   管理台 /api/v1/admin   ·   批量 scripts\\batch_tts.py", font=F(19), fill=MUTED)
check(d, "健康 /api/v1/health   ·   文档 /api/v1/docs   ·   管理台 /api/v1/admin   ·   批量 scripts\\batch_tts.py", F(19), 1320, "api footer1")
d.text((38, 318), "API Key 可选 · 每 Key/IP 60 次/分钟 · 文本 4000 字符 · 与 WebUI 共用同一把生成锁", font=F(19), fill=MUTED)
check(d, "API Key 可选 · 每 Key/IP 60 次/分钟 · 文本 4000 字符 · 与 WebUI 共用同一把生成锁", F(19), 1320, "api footer2")
save(im, "guide-05-api.png")

# 06 质量与可追溯性
im, d = base("06", "评测与可追溯性", "先记录基线和失败样例，再决定改参数还是改代码", 300)
contents = [
    ("24 条固定用例", ["ZH / EN / JA / ES / AR", "数字 · 人名 · 情绪 · 跨语种"]),
    ("自动评分", ["Whisper CER / WER", "WavLM · 音频健康指标"]),
    ("人工盲听", ["清晰 · 自然 · 音色相似度", "情绪贴合 · 稳定性"]),
    ("修复 → 复验", ["0.1.3 尾静音 4/4 通过", "情感 A/B：3 档 × 3 次"]),
]
for i, (title, lines) in enumerate(contents):
    accent = [PURPLE, TEAL, PINK, AMBER][i]
    pale = [(238,234,255), (223,245,242), (250,231,243), (255,241,223)][i]
    step(d, xs[i], 132, boxw, 138, i + 1, title, lines, accent=accent, pale=pale)
    if i < 3:
        arrow(d, xs[i] + boxw + 4, xs[i + 1] - 4, 201)
save(im, "guide-06-quality.png")
