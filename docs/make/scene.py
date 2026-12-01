"""Draws the frames for docs/images/scene.gif. Demo inputs live in /tmp/demo2 (fictional products, studio's own
backdrop scenes, renders from 'studio render'); the ffmpeg steps that make the GIF are in docs/make/gifs.sh."""
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont
W, H, CW, CH = 960, 600, 270, 480
F = "/usr/share/fonts/opentype/inter/"
h1 = ImageFont.truetype(F + "InterDisplay-Bold.otf", 30); lab = ImageFont.truetype(F + "Inter-SemiBold.otf", 16)
small = ImageFont.truetype(F + "Inter-Medium.otf", 14)
LX, RX, Y = 150, W - 150 - CW, 82
for name, prod in (("noir", "cap"), ("honey", "honey"), ("bloom", "perfume")):
    bg = Image.new("RGB", (W, H), (12, 12, 15)); d = ImageDraw.Draw(bg)
    t = "One product photo  →  a lit, shot scene"
    d.text(((W - d.textlength(t, font=h1)) / 2, 24), t, font=h1, fill=(240, 236, 228))
    # left card: the flat photo
    card = Image.new("RGB", (CW, CH), (232, 229, 224))
    p = Image.open(os.path.join(os.environ.get("DEMO", "/tmp/demo2"), f"{prod}.png")).convert("RGBA"); p = p.crop(p.getchannel("A").getbbox()); p.thumbnail((int(CW * .7), int(CH * .62)))
    sh = Image.new("L", card.size, 0)
    ImageDraw.Draw(sh).ellipse((CW / 2 - p.width * .55, CH * .73 - 9, CW / 2 + p.width * .55, CH * .73 + 9), fill=110)
    card.paste((60, 56, 50), (0, 0), sh.filter(ImageFilter.GaussianBlur(7)))
    card.paste(p, ((CW - p.width) // 2, int(CH * .73) - p.height), p)
    m = Image.new("L", (CW, CH), 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, CW - 1, CH - 1), 22, fill=255)
    bg.paste(card, (LX, Y), m)
    for x, s in ((LX, "Your photo"), (RX, "studio  ·  Scenes")):
        d.text((x + (CW - d.textlength(s, font=lab)) / 2, Y + CH + 12), s, font=lab, fill=(200, 196, 188))
    ax = (LX + CW + RX) // 2
    d.polygon([(ax - 26, Y + CH // 2 - 16), (ax + 18, Y + CH // 2), (ax - 26, Y + CH // 2 + 16)], fill=(201, 162, 74))
    for k, n in enumerate(("cut out", "relit", "shadow", "reflection")):
        d.text((ax - 4 - d.textlength(n, font=small) / 2, Y + CH // 2 + 30 + 20 * k), n, font=small, fill=(150, 146, 140))
    bg.save(f"s-{name}.png")
fg = Image.new("RGBA", (W, H), (0, 0, 0, 0)); fd = ImageDraw.Draw(fg)
mask = Image.new("L", (W, H), 255); ImageDraw.Draw(mask).rounded_rectangle((RX, Y, RX + CW - 1, Y + CH - 1), 22, fill=0)
fd.rectangle((RX - 4, Y - 4, RX + CW + 4, Y + CH + 4), fill=(12, 12, 15, 255))
fg.putalpha(Image.composite(fg.getchannel("A"), Image.new("L", (W, H), 0), mask)); fg.save("s-fg.png")
print(RX, Y)
