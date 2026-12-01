"""Draws the frames for docs/images/hero.gif. Demo inputs live in /tmp/demo2 (fictional products, studio's own
backdrop scenes, renders from 'studio render'); the ffmpeg steps that make the GIF are in docs/make/gifs.sh."""
from PIL import Image, ImageDraw, ImageFilter, ImageFont
W, H = 960, 660
SW, SH, B, GAP = 216, 384, 9, 44
F = "/usr/share/fonts/opentype/inter/"
title = ImageFont.truetype(F + "InterDisplay-Black.otf", 74)
tag = ImageFont.truetype(F + "Inter-Medium.otf", 21)
lab = ImageFont.truetype(F + "Inter-SemiBold.otf", 15)
bg = Image.new("RGB", (W, H), (10, 10, 13))
glow = Image.new("RGB", (W, H), (0, 0, 0)); g = ImageDraw.Draw(glow)
for (cx, cy, c) in ((W * .22, H * .78, (120, 70, 20)), (W * .5, H * .70, (60, 60, 75)), (W * .78, H * .78, (100, 50, 80))):
    g.ellipse((cx - 240, cy - 180, cx + 240, cy + 180), fill=c)
glow = glow.filter(ImageFilter.GaussianBlur(110))
bg = Image.blend(bg, glow, 0.55)
d = ImageDraw.Draw(bg)
def centre(text, font, y, fill):
    w = d.textlength(text, font=font); d.text(((W - w) / 2, y), text, font=font, fill=fill)
centre("studio", title, 26, (245, 240, 230))
centre("Product photos in. Scroll-stopping brand videos out.", tag, 116, (205, 200, 190))
centre("Runs on your Mac  ·  free models  ·  no subscriptions", lab, 150, (201, 162, 74))
x0 = (W - (3 * (SW + 2 * B) + 2 * GAP)) // 2
y0 = 200
fg = Image.new("RGBA", (W, H), (0, 0, 0, 0)); f = ImageDraw.Draw(fg)
pos = []
for i, name in enumerate(("Streetwear · Impact", "Honey · Editorial", "Perfume · Karaoke")):
    x = x0 + i * (SW + 2 * B + GAP)
    f.rounded_rectangle((x, y0, x + SW + 2 * B, y0 + SH + 2 * B), 34, fill=(22, 22, 26, 255), outline=(70, 70, 78, 255), width=2)
    f.rounded_rectangle((x + B, y0 + B, x + B + SW, y0 + B + SH), 26, fill=(0, 0, 0, 0))
    f.rounded_rectangle((x + B + SW // 2 - 34, y0 + B + 8, x + B + SW // 2 + 34, y0 + B + 26), 9, fill=(10, 10, 12, 255))
    w = f.textlength(name, font=lab); f.text((x + B + (SW - w) / 2, y0 + SH + 2 * B + 14), name, font=lab, fill=(170, 168, 160, 255))
    pos.append((x + B, y0 + B))
# punch the screen holes fully transparent (rounded_rectangle with alpha 0 doesn't erase)
mask = Image.new("L", (W, H), 255); m = ImageDraw.Draw(mask)
for (x, y) in pos:
    m.rounded_rectangle((x, y, x + SW, y + SH), 26, fill=0)
for (x, y) in pos:   # keep the notch
    m.rounded_rectangle((x + SW // 2 - 34, y + 8, x + SW // 2 + 34, y + 26), 9, fill=255)
fg.putalpha(Image.composite(fg.getchannel("A"), Image.new("L", (W, H), 0), mask))
bg.save("bg.png"); fg.save("fg.png")
print(" ".join(f"{x}:{y}" for x, y in pos), SW, SH)
