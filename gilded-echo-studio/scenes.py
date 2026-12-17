"""Original animated cartoon scenes for documentary moments that no free photograph records.

A scene is an illustrated, clearly labelled reconstruction: flat-vector people and places drawn with PIL, with
small, continuous motion (breathing, blinking, talking, gestures, things moving through the frame). It is used
where the narration describes people at a moment of decision but no openly licensed photo of them exists. It is
never presented as archival evidence: every scene carries a visible tag (default "ILLUSTRATION").

  {"type": "scene", "preset": "meeting", "tag": "ILLUSTRATION", "kicker": "DALLAS, 2000",
   "left": ["NETFLIX", ...], "right": [...], "prop": "$50 MILLION", "sync": ["fifty"]}

Presets (all topic-independent, configured by the spec):
  store      a video-rental style shop at night: shelves of boxes, a new-releases wall, customers browsing, a clerk
             at the counter. "receipt": text printed at the counter (e.g. "LATE FEE  $4.99"); "sign": wall sign text.
  meeting    a negotiation across a table under a night skyline window. "left_label"/"right_label": one label per side
             (generic figures never carry a real person's name); "left_count"/"right_count": people per side; "prop": text on the document pushed across the table (on its sync word).
  boardroom  a board around a long table; "votes": how many raise a hand (one after another, from its sync word);
             "chair": label of the person at the head; "leave": true makes the head of the table stand and walk out.
  couch      a household on a sofa in the glow of a television at night; "screen": text on the TV; "people": 1-3.
  mail       a red envelope travelling from a warehouse to a front door along a dashed route; "from"/"to" labels.
  counter    close two-shot across a shop counter: a clerk and a customer; "receipt" prints and is handed over.
Optional for every preset: "kicker" (gold line at top left), "caption" (small line under it), "tag".
Characters are drawn at twice the size and reduced, so edges stay clean at 1080p.
"""
from __future__ import annotations

import functools
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

W, H = 1920, 1080
SS = 2                                    # supersampling for sprites and static backgrounds

SKIN = [(241, 204, 170), (224, 177, 140), (198, 145, 106), (160, 110, 78), (118, 80, 58)]
HAIR = [(46, 36, 30), (92, 64, 42), (24, 22, 24), (140, 98, 60), (30, 26, 24), (118, 114, 112)]
SUIT = [(44, 50, 66), (66, 58, 52), (34, 38, 44), (78, 84, 98), (96, 62, 54), (56, 72, 66)]
CASUAL = [(176, 64, 52), (52, 96, 150), (210, 170, 70), (90, 130, 96), (150, 96, 150), (226, 226, 220)]
GOLD = (232, 190, 105)
WHITE = (246, 243, 236)
INK = (28, 24, 26)
RED = (200, 40, 36)


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def ease(x):
    x = clamp(x)
    return 0.5 - 0.5 * math.cos(math.pi * x)


def ease_out(x):
    return 1 - (1 - clamp(x)) ** 3


def shade(c, k):
    return tuple(int(clamp(v * k, 0, 255)) for v in c[:3])


def mix(a, b, k):
    return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


def rgba(c, a=1.0):
    return (*c[:3], int(255 * clamp(a)))


def vertical_gradient(size, top, bottom):
    w, h = size
    k = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    arr = np.array(top, np.float32) * (1 - k) + np.array(bottom, np.float32) * k
    return Image.fromarray(np.repeat(arr, w, axis=1).astype(np.uint8))


def radial_light(size, centre, radius, colour, strength):
    """An additive pool of light (lamps, screens)."""
    w, h = size
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt((x - centre[0]) ** 2 + (y - centre[1]) ** 2) / radius
    k = np.clip(1 - r, 0, 1) ** 2 * strength
    return (k[..., None] * np.array(colour, np.float32)).astype(np.float32)


def add_light(image, light):
    arr = np.asarray(image, np.float32) + light
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def vignette(image, strength=0.55):
    w, h = image.size
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt(((x - w / 2) / (w * 0.62)) ** 2 + ((y - h / 2) / (h * 0.68)) ** 2)
    k = 1 - strength * np.clip(r - 0.55, 0, 1) ** 1.4
    return Image.fromarray(np.clip(np.asarray(image, np.float32) * k[..., None], 0, 255).astype(np.uint8))


# ---------------------------------------------------------------- characters

class Person:
    """One cartoon character. Drawn into its own supersampled sprite each frame.

    seated: only the upper body shows (the table hides the rest). gesture: 0..1 how animated the arms are.
    talking: mouth moves. gaze: -1..1 where the eyes look. raise_hand: 0..1. walk: 0..1 walking cycle on."""

    def __init__(self, seed, scale=1.0, outfit='suit', seated=True, label=None, facing=0.0):
        rng = np.random.default_rng(seed)
        self.seed = seed
        self.scale = scale
        self.skin = SKIN[int(rng.integers(len(SKIN)))]
        self.hair = HAIR[int(rng.integers(len(HAIR)))]
        self.hair_style = int(rng.integers(5))
        self.cloth = (SUIT if outfit == 'suit' else CASUAL)[int(rng.integers(6))]
        self.tie = [GOLD, (150, 40, 44), (60, 80, 130), (90, 90, 96)][int(rng.integers(4))]
        self.outfit = outfit
        self.seated = seated
        self.label = label
        self.facing = facing
        self.phase = float(rng.uniform(0, 6.28))
        self.blink_every = float(rng.uniform(2.6, 4.2))

    def sprite(self, t, talking=False, gesture=0.3, gaze=0.0, raise_hand=0.0, walk=0.0, glow=None):
        s = self.scale * SS
        w, h = int(300 * s), int((420 if self.seated else 620) * s)
        img = Image.new('RGBA', (w, h))
        d = ImageDraw.Draw(img)
        cx = w / 2
        breath = math.sin(t * 1.6 + self.phase) * 3 * s
        bob = abs(math.sin(t * 6.0)) * 8 * s if walk else 0
        shoulder_y = (150 if self.seated else 160) * s - breath * 0.3 - bob
        # legs (standing only)
        if not self.seated:
            hip_y = shoulder_y + 230 * s
            stride = math.sin(t * 6.0) * 26 * s * walk
            leg = shade(self.cloth, 0.75)
            for side, swing in ((-1, stride), (1, -stride)):
                x = cx + side * 26 * s
                d.line([(x, hip_y), (x + swing, h - 30 * s)], fill=leg, width=int(40 * s))
                d.ellipse([x + swing - 30 * s, h - 46 * s, x + swing + 34 * s, h - 18 * s], fill=INK)
        # torso
        tw, th = 170 * s, 260 * s
        top = shoulder_y
        body = [(cx - tw / 2, top + 30 * s), (cx - tw / 2 + 14 * s, top), (cx + tw / 2 - 14 * s, top),
                (cx + tw / 2, top + 30 * s), (cx + tw / 2 - 8 * s, top + th), (cx - tw / 2 + 8 * s, top + th)]
        d.polygon(body, fill=self.cloth)
        d.polygon([(cx + 4 * s, top), (cx + tw / 2 - 14 * s, top), (cx + tw / 2, top + 30 * s),
                   (cx + tw / 2 - 8 * s, top + th), (cx + 10 * s, top + th)], fill=shade(self.cloth, 0.86))
        if self.outfit == 'suit':
            d.polygon([(cx - 30 * s, top), (cx + 30 * s, top), (cx, top + 92 * s)], fill=(236, 234, 228))
            d.polygon([(cx - 9 * s, top + 8 * s), (cx + 9 * s, top + 8 * s), (cx + 12 * s, top + 80 * s),
                       (cx, top + 96 * s), (cx - 12 * s, top + 80 * s)], fill=self.tie)
            lap = shade(self.cloth, 0.7)
            d.line([(cx - 30 * s, top), (cx - 8 * s, top + 110 * s)], fill=lap, width=int(5 * s))
            d.line([(cx + 30 * s, top), (cx + 8 * s, top + 110 * s)], fill=lap, width=int(5 * s))
        else:
            d.ellipse([cx - 30 * s, top - 10 * s, cx + 30 * s, top + 24 * s], fill=shade(self.skin, 0.9))
        # arms
        arm = shade(self.cloth, 0.92)
        sway = math.sin(t * 2.3 + self.phase) * gesture
        for side in (-1, 1):
            sx, sy = cx + side * (tw / 2 - 10 * s), top + 26 * s
            if side == 1 and raise_hand > 0:
                lift = ease_out(raise_hand)
                ex, ey = sx + 40 * s, sy - 10 * s - 70 * s * lift
                hx, hy = sx + 54 * s, sy + 90 * s - 250 * s * lift
            elif walk:
                swing = math.sin(t * 6.0 + (0 if side < 0 else math.pi)) * 30 * s * walk
                ex, ey = sx + side * 10 * s + swing * 0.5, sy + 100 * s
                hx, hy = sx + side * 12 * s + swing, sy + 190 * s
            elif self.seated:
                ex, ey = sx + side * 30 * s, sy + 110 * s
                reach = (12 + 30 * max(0.0, sway if side == 1 else -sway)) * s
                hx, hy = sx - side * (20 * s - reach), sy + 150 * s - reach * 1.6
            else:
                ex, ey = sx + side * 20 * s, sy + 105 * s
                hx, hy = sx + side * 22 * s + sway * 18 * s, sy + 200 * s - abs(sway) * 50 * s
            d.line([(sx, sy), (ex, ey), (hx, hy)], fill=arm, width=int(40 * s), joint='curve')
            d.ellipse([hx - 18 * s, hy - 18 * s, hx + 18 * s, hy + 18 * s], fill=self.skin)
        # neck and head
        hx0 = cx + self.facing * 8 * s + math.sin(t * 0.9 + self.phase) * 3 * s
        hy0 = top - 74 * s
        d.rectangle([cx - 20 * s, top - 30 * s, cx + 20 * s, top + 8 * s], fill=shade(self.skin, 0.85))
        hr = 62 * s
        d.ellipse([hx0 - hr - 9 * s, hy0 - 10 * s, hx0 - hr + 13 * s, hy0 + 24 * s], fill=shade(self.skin, 0.92))
        d.ellipse([hx0 + hr - 13 * s, hy0 - 10 * s, hx0 + hr + 9 * s, hy0 + 24 * s], fill=shade(self.skin, 0.92))
        d.ellipse([hx0 - hr, hy0 - hr * 1.08, hx0 + hr, hy0 + hr * 1.12], fill=self.skin)
        self.draw_hair(d, hx0, hy0, hr, s)
        # face
        gx = gaze * 9 * s + self.facing * 10 * s
        blink = (t + self.phase) % self.blink_every < 0.13
        for side in (-1, 1):
            ex = hx0 + side * 23 * s + gx * 0.6
            ey = hy0 + 4 * s
            if blink:
                d.line([(ex - 9 * s, ey), (ex + 9 * s, ey)], fill=INK, width=int(4 * s))
            else:
                d.ellipse([ex - 8 * s, ey - 10 * s, ex + 8 * s, ey + 10 * s], fill=(250, 250, 248))
                d.ellipse([ex - 5 * s + gx * 0.4, ey - 6 * s, ex + 5 * s + gx * 0.4, ey + 6 * s], fill=INK)
            brow = -6 * s * (1 if talking and math.sin(t * 3 + side) > 0.6 else 0)
            d.line([(ex - 12 * s, ey - 20 * s + brow), (ex + 12 * s, ey - 22 * s + brow)],
                   fill=shade(self.hair, 0.8), width=int(5 * s))
        d.line([(hx0 + gx * 0.5, hy0 + 14 * s), (hx0 + gx * 0.5 + 5 * s, hy0 + 30 * s)],
               fill=shade(self.skin, 0.75), width=int(4 * s))
        mouth_y = hy0 + 48 * s
        if talking:
            o = (0.5 + 0.5 * math.sin(t * 13 + self.phase)) * (0.5 + 0.5 * math.sin(t * 5.3))
            d.ellipse([hx0 - 14 * s + gx * 0.4, mouth_y - 5 * s, hx0 + 14 * s + gx * 0.4, mouth_y + (4 + 13 * o) * s],
                      fill=(110, 46, 44))
        else:
            d.arc([hx0 - 16 * s + gx * 0.4, mouth_y - 12 * s, hx0 + 16 * s + gx * 0.4, mouth_y + 6 * s], 20, 160,
                  fill=(120, 60, 54), width=int(4 * s))
        if glow:                                      # cool screen light washing over the front of the figure
            wash = Image.new('RGBA', img.size, rgba(glow, 0.0))
            wash.putalpha(img.getchannel('A').point(lambda v: int(v * 0.18)))
            img = Image.alpha_composite(img, wash)
        return img.reduce(SS)

    def draw_hair(self, d, x, y, r, s):
        c = self.hair
        style = self.hair_style
        if style == 0:      # short, side part
            d.chord([x - r - 2 * s, y - r * 1.18, x + r + 2 * s, y + r * 0.5], 180, 360, fill=c)
            d.polygon([(x - r, y - 10 * s), (x - r + 6 * s, y - 50 * s), (x - 20 * s, y - 40 * s)], fill=c)
        elif style == 1:    # receding / short crop
            d.chord([x - r - 3 * s, y - r * 0.95, x - r + 26 * s, y + 18 * s], 90, 270, fill=c)
            d.chord([x + r - 26 * s, y - r * 0.95, x + r + 3 * s, y + 18 * s], 270, 90, fill=c)
            d.arc([x - r * 0.8, y - r * 1.1, x + r * 0.8, y - r * 0.3], 200, 340, fill=shade(c, 1.1), width=int(6 * s))
        elif style == 2:    # long
            d.chord([x - r - 6 * s, y - r * 1.2, x + r + 6 * s, y + r * 0.7], 180, 360, fill=c)
            d.rectangle([x - r - 6 * s, y - 10 * s, x - r + 16 * s, y + r * 1.25], fill=c)
            d.rectangle([x + r - 16 * s, y - 10 * s, x + r + 6 * s, y + r * 1.25], fill=c)
        elif style == 3:    # swept back
            d.chord([x - r - 2 * s, y - r * 1.25, x + r + 2 * s, y + r * 0.4], 175, 365, fill=c)
        else:               # curly / full
            for k in range(9):
                a = math.pi + k * math.pi / 8
                px, py = x + math.cos(a) * r * 0.92, y - 8 * s + math.sin(a) * r * 1.02
                d.ellipse([px - 24 * s, py - 24 * s, px + 24 * s, py + 24 * s], fill=c)


def paste_sprite(canvas, sprite, x, y, anchor='bottom'):
    """x is the sprite's centre, y its bottom edge (or top with anchor='top')."""
    px = int(x - sprite.width / 2)
    py = int(y - sprite.height) if anchor == 'bottom' else int(y)
    canvas.alpha_composite(sprite, (px, py))


# ---------------------------------------------------------------- text overlays

def font(name, size):
    import graphics
    return graphics.font(name, size)


def tag_overlay(layer, spec, t):
    d = ImageDraw.Draw(layer)
    a = ease_out((t - 0.1) / 0.8)
    x, y = 64, 92
    if spec.get('kicker'):
        f = font('medium', 34)
        d.text((x, y), spec['kicker'], font=f, fill=rgba(GOLD, a), anchor='ls')
        d.line([(x, y + 18), (x + 120 * a, y + 18)], fill=rgba(GOLD, 0.9 * a), width=3)
        y += 58
    if spec.get('caption'):
        d.text((x, y), spec['caption'], font=font('regular', 30), fill=rgba(WHITE, 0.85 * a), anchor='ls')
    tag = spec.get('tag', 'ILLUSTRATION')
    if tag:
        f = font('medium', 22)
        tw = d.textlength(tag, font=f) + 26
        d.rounded_rectangle([W - 64 - tw, 60, W - 64, 96], radius=6, fill=(0, 0, 0, 120),
                            outline=rgba(WHITE, 0.35))
        d.text((W - 64 - tw / 2, 86), tag, font=f, fill=rgba(WHITE, 0.75), anchor='ms')


def label_text(layer, x, y, text, a=1.0, size=30, colour=WHITE):
    d = ImageDraw.Draw(layer)
    f = font('demi', size)
    tw = d.textlength(text, font=f)
    d.rounded_rectangle([x - tw / 2 - 16, y - size - 6, x + tw / 2 + 16, y + 12], radius=8,
                        fill=(12, 10, 12, int(170 * a)))
    d.text((x, y), text, font=f, fill=rgba(colour, a), anchor='ms')


def times(spec, n=1, default=0.8):
    got = list(spec.get('times') or [])
    while len(got) < n:
        got.append(got[-1] + 0.9 if got else default)
    return got


# ---------------------------------------------------------------- static sets (cached)

@functools.lru_cache(maxsize=4)
def skyline(seed=4):
    """A night city through a window (drawn once at 2x, returned at 1x)."""
    w, h = 1300 * SS, 520 * SS
    img = vertical_gradient((w, h), (18, 22, 46), (70, 52, 70)).convert('RGBA')
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(seed)
    for layer, (k, base) in enumerate(((0.55, 200), (0.75, 120), (1.0, 40))):
        x = -20
        while x < w:
            bw = int(rng.integers(60, 160)) * SS // 2 * 2
            bh = int(rng.integers(base, base + 260)) * SS
            colour = shade((44, 46, 70), k)
            d.rectangle([x, h - bh, x + bw, h], fill=colour)
            if layer == 2:
                for wy in range(h - bh + 20, h - 10, 26 * SS):
                    for wx in range(x + 12, x + bw - 12, 22 * SS):
                        if rng.random() < 0.38:
                            d.rectangle([wx, wy, wx + 9 * SS, wy + 12 * SS], fill=(250, 214, 140))
            x += bw + int(rng.integers(4, 30))
    return img.reduce(SS)


@functools.lru_cache(maxsize=8)
def set_meeting():
    img = vertical_gradient((W, H), (40, 34, 40), (22, 18, 22))
    d = ImageDraw.Draw(img)
    win = skyline()
    img.paste(win.convert('RGB'), (310, 120))
    d.rectangle([300, 110, 1620, 650], outline=(16, 14, 16), width=20)
    for x in (740, 1180):
        d.rectangle([x - 8, 110, x + 8, 650], fill=(16, 14, 16))
    img = add_light(img, radial_light((W, H), (960, 300), 900, (60, 44, 30), 0.9))
    return img


def table_layer():
    t = Image.new('RGBA', (W, H))
    d = ImageDraw.Draw(t)
    d.polygon([(170, 760), (1750, 760), (1920, 1080), (0, 1080)], fill=(74, 50, 38))
    d.polygon([(170, 760), (1750, 760), (1760, 780), (160, 780)], fill=(120, 86, 60))
    d.line([(170, 760), (1750, 760)], fill=(160, 120, 84), width=4)
    return t


@functools.lru_cache(maxsize=2)
def table_cached():
    return table_layer()


@functools.lru_cache(maxsize=8)
def set_store(sign):
    img = vertical_gradient((W, H), (30, 34, 62), (18, 18, 30))
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(11)
    palette = [(214, 64, 52), (240, 196, 70), (64, 120, 200), (230, 230, 224), (70, 160, 110), (150, 80, 160),
               (30, 30, 34), (240, 120, 60)]
    d.rectangle([0, 200, W, 760], fill=(26, 28, 48))
    for row_y in (250, 400, 550):                            # three shelves of cases along the back wall
        d.rectangle([60, row_y + 128, 1860, row_y + 140], fill=(16, 16, 22))
        x = 70
        while x < 1850:
            bw = int(rng.integers(22, 34))
            c = palette[int(rng.integers(len(palette)))]
            d.rectangle([x, row_y + int(rng.integers(0, 14)), x + bw - 4, row_y + 128], fill=c)
            d.rectangle([x, row_y + 34, x + bw - 4, row_y + 46], fill=shade(c, 0.6))
            x += bw
    d.rectangle([0, 150, W, 216], fill=(16, 40, 110))
    f = font('heavy', 44)
    d.text((W / 2, 198), sign, font=f, fill=(250, 214, 72), anchor='ms')
    d.polygon([(0, 760), (W, 760), (W, H), (0, H)], fill=(58, 56, 66))
    for k in range(0, W, 160):                                 # floor tiles
        d.line([(k, 760), (k * 1.3 - 280, H)], fill=(66, 64, 76), width=2)
    img = add_light(img, radial_light((W, H), (W / 2, 120), 1100, (60, 60, 70), 0.7))
    return img


@functools.lru_cache(maxsize=4)
def set_living_room():
    img = vertical_gradient((W, H), (24, 24, 38), (12, 12, 18))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 700, W, H], fill=(36, 30, 32))
    d.rectangle([140, 200, 400, 500], fill=(20, 24, 40))           # night window
    d.line([(270, 200), (270, 500)], fill=(12, 12, 16), width=10)
    d.line([(140, 350), (400, 350)], fill=(12, 12, 16), width=10)
    d.rectangle([130, 190, 410, 510], outline=(12, 12, 16), width=12)
    d.ellipse([300, 240, 340, 280], fill=(220, 220, 200))         # moon
    # sofa (seen from the side of the TV)
    d.rounded_rectangle([420, 520, 1320, 820], radius=40, fill=(92, 52, 46))
    d.rounded_rectangle([380, 640, 1360, 880], radius=40, fill=(110, 62, 54))
    d.rounded_rectangle([360, 600, 470, 880], radius=36, fill=(102, 58, 50))
    d.rounded_rectangle([1270, 600, 1380, 880], radius=36, fill=(102, 58, 50))
    return img


@functools.lru_cache(maxsize=2)
def set_boardroom():
    img = vertical_gradient((W, H), (46, 42, 44), (24, 22, 24))
    d = ImageDraw.Draw(img)
    for x in range(120, W, 260):                                  # wood panels
        d.rectangle([x, 100, x + 230, 640], fill=(58, 46, 40))
        d.rectangle([x + 10, 110, x + 220, 630], outline=(70, 56, 48), width=3)
    d.rectangle([840, 170, 1080, 520], fill=(26, 24, 26))           # door at the back
    d.rectangle([852, 182, 1068, 508], fill=(40, 34, 32))
    d.ellipse([1040, 340, 1056, 356], fill=GOLD)
    img = add_light(img, radial_light((W, H), (960, 0), 900, (70, 56, 40), 1.0))
    return img


@functools.lru_cache(maxsize=2)
def set_counter():
    img = set_store('').copy()
    img = img.filter(ImageFilter.GaussianBlur(7))
    return Image.eval(img, lambda v: int(v * 0.7))


# ---------------------------------------------------------------- presets

def scene_meeting(spec, t, seconds):
    frame = set_meeting().copy().convert('RGBA')
    left = spec.get('left') or [''] * int(spec.get('left_count', 3))
    right = spec.get('right') or [''] * int(spec.get('right_count', 2))
    cue = times(spec, 1, default=max(1.0, seconds * 0.45))[0]
    speaker = 'left' if (t // 2.2) % 2 == 0 else 'right'
    people = []
    gap = 250 if len(left) > 2 else 290
    for i, label in enumerate(left):
        x = 250 + i * gap
        people.append((Person(int(spec.get('seed', 100)) + i, 1.28, facing=0.7, label=label), x, 'left'))
    for i, label in enumerate(right):
        x = 1670 - i * gap
        people.append((Person(int(spec.get('seed', 100)) + 100 + i, 1.28, facing=-0.7, label=label), x, 'right'))
    for p, x, side in people:
        talk = side == speaker and p is people[0 if side == 'left' else len(left)][0]
        sprite = p.sprite(t, talking=talk, gesture=0.6 if talk else 0.15, gaze=0.8 if side == 'left' else -0.8)
        paste_sprite(frame, sprite, x, 830)
    frame.alpha_composite(table_cached())
    if spec.get('prop'):                                     # a folder slides across the table on its word
        p = ease(clamp((t - cue) / 1.4))
        x = 640 + (1180 - 640) * p
        d = ImageDraw.Draw(frame)
        d.polygon([(x - 120, 860), (x + 120, 860), (x + 150, 960), (x - 150, 960)], fill=(236, 230, 214))
        d.polygon([(x - 120, 860), (x + 120, 860), (x + 124, 870), (x - 124, 870)], fill=(200, 192, 176))
        d.text((x, 926), spec['prop'], font=font('heavy', 34), fill=(30, 26, 26), anchor='ms')
    layer = Image.new('RGBA', (W, H))
    a = ease_out((t - 0.4) / 0.8)
    for p, x, side in people:
        if p.label:
            label_text(layer, x, 290, p.label, a=a, size=28)
    for side, xs in (('left', [x for _, x, sd in people if sd == 'left']),
                     ('right', [x for _, x, sd in people if sd == 'right'])):
        if spec.get(side + '_label') and xs:          # a group label: generic figures never claim a real likeness
            label_text(layer, sum(xs) / len(xs), 280, spec[side + '_label'], a=a, size=30, colour=GOLD)
    frame.alpha_composite(layer)
    return frame


def scene_store(spec, t, seconds):
    frame = set_store(spec.get('sign', 'NEW RELEASES')).copy().convert('RGBA')
    browsers = [(Person(31, 0.95, outfit='casual', seated=False), 280, 0.0),
                (Person(32, 0.85, outfit='casual', seated=False), 620, 1.3),
                (Person(33, 1.0, outfit='casual', seated=False), 950, 2.1)]
    for p, x0, ph in browsers:
        drift = math.sin(t * 0.35 + ph) * 45
        walking = abs(math.cos(t * 0.35 + ph)) > 0.55
        sprite = p.sprite(t, walk=0.6 if walking else 0.0, gesture=0.2, gaze=-0.9)
        paste_sprite(frame, sprite, x0 + drift, 940)
    # counter and clerk on the right
    clerk = Person(40, 1.0, outfit='casual')
    paste_sprite(frame, clerk.sprite(t, talking=bool(spec.get('receipt')), gesture=0.3, gaze=-0.6), 1640, 830)
    d = ImageDraw.Draw(frame)
    d.rectangle([1440, 780, 1920, 1080], fill=(18, 40, 108))
    d.rectangle([1440, 770, 1920, 792], fill=(250, 214, 72))
    if spec.get('receipt'):
        print_receipt(frame, spec, t, (1110, 560), width=320)
    return frame


def print_receipt(frame, spec, t, at, width=360):
    """A paper slip that prints upward line by line; the last line is the one that matters (red)."""
    cue = times(spec, 1, default=0.8)[0]
    p = ease_out((t - cue) / 1.2)
    if p <= 0:
        return
    x, y = at
    lines = spec['receipt'].split('\n')[:4]
    full = 60 + 50 * len(lines)
    h = int(full * p)
    d = ImageDraw.Draw(frame)
    bottom = y + full
    d.rectangle([x, bottom - h, x + width, bottom], fill=(246, 244, 236))
    for k in range(0, width, 20):
        d.polygon([(x + k, bottom), (x + k + 10, bottom + 12), (x + k + 20, bottom)], fill=(246, 244, 236))
    for i, line in enumerate(lines):
        ly = bottom - h + 58 + i * 50
        if ly < bottom - 8:
            colour = RED if i == len(lines) - 1 else (40, 36, 36)
            f = font('demi', 30)
            while d.textlength(line, font=f) > width - 30 and f.size > 18:
                f = font('demi', f.size - 2)
            while d.textlength(line, font=f) > width - 30 and len(line) > 2:
                line = line[:-2].rstrip() + '…'
            d.text((x + width / 2, ly), line, font=f, fill=colour, anchor='ms')


def scene_counter(spec, t, seconds):
    frame = set_counter().copy().convert('RGBA')
    clerk = Person(40, 1.5, outfit='casual')
    customer = Person(55, 1.55, outfit='casual')
    speaking = (t // 2.0) % 2 == 0
    paste_sprite(frame, clerk.sprite(t, talking=speaking, gesture=0.5, gaze=0.8), 1400, 880)
    paste_sprite(frame, customer.sprite(t, talking=not speaking, gesture=0.4, gaze=-0.8), 520, 900)
    d = ImageDraw.Draw(frame)
    d.rectangle([0, 820, W, H], fill=(18, 40, 108))
    d.rectangle([0, 806, W, 830], fill=(250, 214, 72))
    if spec.get('receipt'):
        print_receipt(frame, spec, t, (780, 520), width=360)
    return frame


def scene_couch(spec, t, seconds):
    base = set_living_room()
    flicker = 0.75 + 0.25 * math.sin(t * 7.1) * math.sin(t * 2.3)
    screen_colour = (120, 170, 255)
    light = radial_light((W, H), (1640, 560), 1250, screen_colour, 0.5 * flicker)
    frame = add_light(base, light).convert('RGBA')
    n = int(spec.get('people', 2))
    seats = {1: [860], 2: [700, 1020], 3: [600, 860, 1120]}[max(1, min(3, n))]
    for i, x in enumerate(seats):
        p = Person(60 + i, 1.15, outfit='casual')
        p.facing = 0.8
        sprite = p.sprite(t, gesture=0.1, gaze=1.0, glow=screen_colour)
        paste_sprite(frame, sprite, x, 770)
    d = ImageDraw.Draw(frame)
    d.rounded_rectangle([380, 700, 1360, 900], radius=40, fill=(110, 62, 54))      # seat front over the legs
    d.rounded_rectangle([360, 640, 470, 900], radius=36, fill=(102, 58, 50))
    d.rounded_rectangle([1270, 640, 1380, 900], radius=36, fill=(102, 58, 50))
    # the television on a low cabinet at the right, angled toward the sofa
    d.rectangle([1440, 760, 1880, 900], fill=(46, 34, 30))
    d.rectangle([1640, 720, 1680, 760], fill=(20, 20, 22))
    d.polygon([(1420, 400), (1890, 430), (1890, 740), (1420, 720)], fill=(12, 12, 14))
    d.polygon([(1440, 416), (1870, 444), (1870, 722), (1440, 702)], fill=shade(screen_colour, 0.35 + 0.15 * flicker))
    if spec.get('screen'):
        a = ease_out((t - 0.4) / 0.8)
        card = screen_card(spec['screen'], a).resize((420, 242))
        frame.alpha_composite(card, (1445, 448))
    if spec.get('bowl', True):
        d.ellipse([1150, 840, 1270, 880], fill=(170, 40, 40))
        for k in range(9):
            px = 1166 + (k * 37) % 90
            d.ellipse([px, 822 - (k % 3) * 8, px + 22, 844 - (k % 3) * 8], fill=(250, 240, 210))
    return frame


@functools.lru_cache(maxsize=8)
def _screen_card_full(text):
    card = Image.new('RGBA', (520, 300))
    d = ImageDraw.Draw(card)
    d.rounded_rectangle([0, 0, 519, 299], radius=18, fill=(8, 10, 16, 235), outline=(120, 170, 255, 200), width=4)
    lines = text.split('\n')
    for i, line in enumerate(lines[:3]):
        d.text((260, 140 + (i - (len(lines) - 1) / 2) * 70), line, font=font('heavy', 50 if i == 0 else 34),
               fill=WHITE if i else GOLD, anchor='mm')
    return card


def screen_card(text, a):
    card = _screen_card_full(text).copy()
    card.putalpha(card.getchannel('A').point(lambda v: int(v * a)))
    return card


def scene_mail(spec, t, seconds):
    frame = vertical_gradient((W, H), (34, 48, 82), (20, 24, 36)).convert('RGBA')
    d = ImageDraw.Draw(frame)
    d.rectangle([0, 760, W, H], fill=(40, 56, 46))
    # warehouse (left) and a house (right)
    d.rectangle([110, 420, 620, 760], fill=(70, 74, 86))
    d.polygon([(90, 430), (365, 300), (640, 430)], fill=(56, 58, 70))
    for k in range(4):
        d.rectangle([150 + k * 115, 600, 240 + k * 115, 760], fill=(44, 46, 54))
    d.rectangle([1380, 470, 1780, 760], fill=(196, 170, 140))
    d.polygon([(1350, 480), (1580, 320), (1810, 480)], fill=(120, 60, 52))
    d.rectangle([1540, 600, 1620, 760], fill=(80, 50, 40))
    d.rectangle([1420, 540, 1500, 610], fill=(250, 220, 140))
    d.rectangle([1680, 540, 1760, 610], fill=(250, 220, 140))
    d.rectangle([1300, 640, 1316, 760], fill=(60, 60, 64))           # mailbox
    d.rounded_rectangle([1262, 600, 1356, 650], radius=16, fill=(60, 70, 120))
    # route
    pts = [(620 + (1300 - 620) * k / 60, 560 - math.sin(math.pi * k / 60) * 240) for k in range(61)]
    for i in range(0, 60, 3):
        d.line([pts[i], pts[i + 1]], fill=rgba(GOLD, 0.7), width=5)
    cue = times(spec, 1, default=0.5)[0]
    cycle = max(2.6, min(4.0, seconds * 0.6))
    p = ease(((t - cue) % (cycle + 0.6)) / cycle) if t >= cue else 0
    i = min(60, int(p * 60))
    ex, ey = pts[i]
    env = Image.new('RGBA', (180, 120))
    ed = ImageDraw.Draw(env)
    ed.rounded_rectangle([0, 0, 179, 119], radius=8, fill=RED)
    ed.polygon([(0, 0), (90, 62), (180, 0)], fill=shade(RED, 0.8))
    env = env.rotate(-10 + 20 * p, resample=Image.Resampling.BICUBIC, expand=True)
    frame.alpha_composite(env, (int(ex - env.width / 2), int(ey - env.height / 2)))
    layer = Image.new('RGBA', (W, H))
    a = ease_out((t - 0.3) / 0.8)
    if spec.get('from'):
        label_text(layer, 365, 280, spec['from'], a)
    if spec.get('to'):
        label_text(layer, 1580, 300, spec['to'], a)
    frame.alpha_composite(layer)
    return frame


def scene_boardroom(spec, t, seconds):
    frame = set_boardroom().copy().convert('RGBA')
    votes = int(spec.get('votes', 0))
    cue = times(spec, 1, default=1.0)[0]
    seats = [(330, 0.85), (560, 0.92), (790, 1.0), (1130, 1.0), (1360, 0.92), (1590, 0.85)]
    order = [3, 1, 4, 0, 5, 2]
    leave = bool(spec.get('leave'))
    head = Person(300, 1.05, label=spec.get('chair'), seated=not leave)
    if leave:                                               # the chair stands, turns and walks out of the door
        p = ease((t - cue) / max(2.5, seconds - cue - 0.8))
        x = 960 + (960 - 960) * p
        scale = 1.0 - 0.35 * p
        walker = Person(300, 1.05 * scale, seated=False)
        sprite = walker.sprite(t, walk=1.0 if 0 < p < 1 else 0.0, gesture=0.0)
        sprite.putalpha(sprite.getchannel('A').point(lambda v: int(v * (1 - ease((p - 0.82) / 0.18)))))
        paste_sprite(frame, sprite, x, 790 - 270 * p)
    else:
        paste_sprite(frame, head.sprite(t, talking=True, gesture=0.4), 960, 800)
    for i, (x, sc) in enumerate(seats):
        p = Person(400 + i, sc, facing=0.5 if x < 960 else -0.5)
        rank = order.index(i)
        hand = clamp((t - cue - rank * 0.45) / 0.6) if rank < votes else 0.0
        paste_sprite(frame, p.sprite(t, raise_hand=hand, gesture=0.1, gaze=0.5 if x < 960 else -0.5), x, 800)
    frame.alpha_composite(table_cached())
    if spec.get('chair') and not leave:
        layer = Image.new('RGBA', (W, H))
        label_text(layer, 960, 400, spec['chair'], ease_out((t - 0.4) / 0.8), size=26)
        frame.alpha_composite(layer)
    return frame


PRESETS = dict(meeting=scene_meeting, store=scene_store, counter=scene_counter, couch=scene_couch, mail=scene_mail,
               boardroom=scene_boardroom)


def camera(image, t, seconds, spec):
    """A slow, smooth push-in (or pull-out) on the finished picture."""
    amount = float(spec.get('zoom', 0.05))
    k = ease(t / max(seconds, 0.1))
    z = 1 + amount * (k if amount >= 0 else (1 - k))
    if z == 1:
        return image
    cw, ch = W / z, H / z
    fx, fy = spec.get('focus', (0.5, 0.45))
    left = (W - cw) * fx
    top = (H - ch) * fy
    return image.transform((W, H), Image.Transform.EXTENT, (left, top, left + cw, top + ch), Image.Resampling.BILINEAR)


def draw(layer, spec, t, seconds):
    """graphics.DRAW entry: paint the full scene (opaque) onto the graphic layer."""
    preset = PRESETS[spec.get('preset', 'meeting')]
    picture = vignette(camera(preset(spec, t, seconds).convert('RGB'), t, seconds, spec), 0.5).convert('RGBA')
    tag_overlay(picture, spec, t)
    layer.alpha_composite(picture)
