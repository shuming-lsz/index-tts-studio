from pathlib import Path

from PIL import Image, ImageDraw

S = 512
img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
px = img.load()
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * (S - 1))
        if t < 0.5:
            u = t / 0.5
            r = int(255 * (1-u) + 255 * u); g = int(190 * (1-u) + 143 * u); b = int(126 * (1-u) + 184 * u)
        else:
            u = (t - 0.5) / 0.5
            r = int(255 * (1-u) + 160 * u); g = int(143 * (1-u) + 150 * u); b = int(184 * (1-u) + 255 * u)
        px[x, y] = (r, g, b, 255)
mask = Image.new('L', (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((24, 24, S-24, S-24), radius=122, fill=255)
img.putalpha(mask)
draw = ImageDraw.Draw(img)
bars = [(165, 210, 300), (235, 128, 384), (305, 80, 432), (375, 150, 362)]
for x, top, bottom in bars:
    draw.rounded_rectangle((x, top, x+62, bottom), radius=31, fill=(255, 255, 255, 244))
# little accent dot
draw.ellipse((376, 254, 420, 298), fill=(255, 250, 221, 255))
packaging_dir = Path(__file__).resolve().parent
img.save(packaging_dir / "app-icon.png")
img.save(packaging_dir / "app.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
print('icon saved')