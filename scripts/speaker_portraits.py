"""Portraits of the researchers for the invitations (docs/INVITATIONS.md): business wear, head to chest, the same head size in each.

usage: python scripts/speaker_portraits.py <folder with the character pictures> [folder for the website's .webp copies] [only these ids, by comma]
Writes maya_sawa/services/social/speakers/<id>.jpg. A new picture needs its line in PEOPLE; look at the result before committing.
"""
import random
import sys
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parents[1] / "maya_sawa" / "services" / "social" / "speakers"
# file, centre of the head, top of the hair, chin (pixels of the source)
PEOPLE = {"maya": ("MayaBusiness.png", 1743, 1429, 1995), "chin": ("reporter陳子晴.png", 534, 292, 490), "uiobbeci": ("UiobbeciBusiness.png", 1754, 2229, 2805),
          "kagura": ("KaguraBusiness.png", 1747, 1731, 2281), "shuan": ("ShuanBusiness.png", 1833, 2133, 2647),
          "yui": ("YuiBusiness.png", 1640, 2160, 2650), "doire": ("DoireBusiness.png", 1734, 1165, 1777)}
BACK = {"maya": ((98, 108, 122), (52, 59, 71)), "chin": ((244, 226, 196), (205, 172, 128)), "uiobbeci": ((158, 170, 194), (98, 110, 138)),
        "kagura": ((206, 214, 226), (140, 152, 172)), "shuan": ((232, 220, 204), (176, 156, 134)), "yui": ((214, 226, 224), (146, 166, 166)), "doire": ((216, 206, 226), (150, 138, 168))}
W, H = 640, 800
HEAD, TOP = .685, .08     # height of the head and the room above it, as parts of the picture


def person(name, source):
    file, cx, top, chin = PEOPLE[name]
    image = Image.open(source / file).convert("RGBA")
    tall = (chin - top) / HEAD
    wide = tall * W / H
    box = (cx - wide / 2, top - TOP * tall, cx + wide / 2, top - TOP * tall + tall)
    return image.crop(tuple(round(v) for v in box)).resize((W, H), Image.LANCZOS)


def alpha_of(cut):
    """The person without the white studio: the picture's own transparency, or what is not white and touches the top or the sides."""
    a = cut.getchannel("A")
    if a.getextrema()[0] < 10:
        return a.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(1))   # the cut-out has a dark rim
    rgb = cut.convert("RGB")
    light = rgb.convert("L").point(lambda v: 255 if v > 236 else 0)
    seen = Image.new("L", (W, H), 0)
    px, out = light.load(), seen.load()
    queue = deque([(x, 0) for x in range(W)] + [(0, y) for y in range(H * 3 // 4)] + [(W - 1, y) for y in range(H * 3 // 4)])
    while queue:
        x, y = queue.popleft()
        if 0 <= x < W and 0 <= y < H and px[x, y] and not out[x, y]:
            out[x, y] = 255
            queue.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    return ImageChops.invert(seen.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1.2)))


def studio(colours):
    """A soft studio wall, lighter behind the head."""
    light, dark = colours
    wall = Image.new("RGB", (W, H), dark)
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((-W * .25, -H * .2, W * 1.25, H * .95), fill=255)
    wall.paste(Image.new("RGB", (W, H), light), (0, 0), glow.filter(ImageFilter.GaussianBlur(130)))
    # a painted canvas: large soft patches, always the same ones
    noise = Image.new("L", (10, 12))
    noise.putdata([random.Random(sum(dark) + n).randrange(56, 200) for n in range(120)])
    patches = noise.resize((W, H), Image.BICUBIC).filter(ImageFilter.GaussianBlur(48))
    return ImageChops.soft_light(wall, Image.merge("RGB", (patches,) * 3))


def portrait(name, source):
    cut = person(name, source)
    wall = studio(BACK[name])
    white = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    white.alpha_composite(cut)
    mask = alpha_of(cut)
    # near the edge the hair keeps its white fringe in the source: multiply there, so the wall shows through it
    blended = Image.composite(white.convert("RGB"), ImageChops.multiply(white.convert("RGB"), wall), mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(1.5)))
    return Image.composite(blended, wall, mask)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for who in (sys.argv[3].split(",") if len(sys.argv) > 3 else PEOPLE):
        picture = portrait(who, Path(sys.argv[1]))
        picture.save(OUT / f"{who}.jpg", quality=90, optimize=True)
        if len(sys.argv) > 2:
            picture.resize((480, 600), Image.LANCZOS).save(Path(sys.argv[2]) / f"speaker-{who}.webp", quality=84, method=6)
        print(who, (OUT / f"{who}.jpg").stat().st_size)
