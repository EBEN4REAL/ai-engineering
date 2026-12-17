"""Original animated graphics for Gilded Echo documentaries: dark backgrounds, gold accents.

Every graphic is drawn frame by frame with PIL from a small spec in the script, e.g.
  {"type": "date", "kicker": "MONDAY", "text": "SEPTEMBER 15, 2008", "sub": "Lehman Brothers files for bankruptcy"}
  {"type": "counter", "to": 700, "prefix": "$", "suffix": " BILLION", "label": "...", "color": "red", "arrow": "down"}
  {"type": "chart", "series": "unemployment", "from": "2006-01", "to": "2010-12", "title": "...", "unit": "%",
   "annotations": [{"date": "2008-09", "label": "Lehman collapses"}], "source": "..."}
  {"type": "quote", "text": "...", "who": "...", "when": "..."}
  {"type": "bars", "title": "...", "items": [{"label": "...", "value": 1, "display": "1x"}]}
  {"type": "flow", "title": "...", "nodes": [{"label": "...", "sub": "..."}]}
  {"type": "icons", "count": 13, "marked": 12, "title": "...", "label": "..."}
  {"type": "title", "text": "2008", "sub": "..."}
  {"type": "statement", "lines": ["...", "..."], "big": 0}
  {"type": "portrait", "backdrop": "File:....jpg", "crop": [0.3, 0, 0.7, 0.8], "name": "...", "role": "...",
   "kicker": "1992", "caption": "Pictured in 1972"}   (the real photo, framed, with a name label)
Optional "backdrop": a picture shown darkened behind the graphic (the shot's chosen image).
Optional "sync": words of the narration; studio.py turns them into "times" (seconds into the shot) so each
element lands on its word: counter/chart finish, flow nodes, bars and statement lines appear, icons start
marking. Quotes reveal word by word on the narrator's own timing ("word_times") when the text is spoken.
"""
import csv
import datetime
import functools
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import settings

VERSION = 5                    # 5: verdicts inside the subtitle-safe area, counters hidden until they count
W, H, FPS = 1920, 1080, 30
SAFE_TOP, SAFE_BOTTOM = H * 0.12, H * 0.80     # graphics stay above SAFE_BOTTOM: burned-in subtitles live below
GOLD = (232, 190, 105)
WHITE = (246, 243, 236)
GREY = (150, 146, 138)
DIM = (92, 90, 86)
RED = (222, 72, 58)
GREEN = (96, 188, 126)
COLORS = {'gold': GOLD, 'red': RED, 'green': GREEN, 'white': WHITE}
FONTS = settings.FONTS          # logical names; GILDED_ECHO_FONT_DIR can replace each file (settings.py)
SERIES_DIR = Path(__file__).resolve().parent / 'data/series'


@functools.lru_cache(maxsize=None)
def font(name, size):
    path, index = settings.font_file(name)
    return ImageFont.truetype(path, int(size), index=index)


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def progress(t, start, duration):
    return clamp((t - start) / duration) if duration > 0 else float(t >= start)


def ease_out(x):
    return 1 - (1 - x) ** 3


def ease_in_out(x):
    return 0.5 - 0.5 * math.cos(math.pi * x)


def rgba(color, alpha):
    return (*color[:3], int(255 * clamp(alpha)))


def color_of(spec, default=GOLD):
    value = spec.get('color', default)
    return COLORS.get(value, default) if isinstance(value, str) else tuple(value)


# ---------------------------------------------------------------- text helpers

def text_width(draw, text, fnt, tracking=0):
    if not tracking:
        return draw.textlength(text, font=fnt)
    return sum(draw.textlength(ch, font=fnt) for ch in text) + tracking * (len(text) - 1)


def draw_text(draw, x, y, text, fnt, fill, tracking=0, anchor='ls'):
    """Draw text with optional letter spacing; x is the left edge, y the baseline (anchor 'ls')."""
    if not tracking:
        draw.text((x, y), text, font=fnt, fill=fill, anchor=anchor)
        return
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill, anchor=anchor)
        x += draw.textlength(ch, font=fnt) + tracking


def centered(draw, y, text, fnt, fill, tracking=0, cx=W / 2):
    draw_text(draw, cx - text_width(draw, text, fnt, tracking) / 2, y, text, fnt, fill, tracking)


def wrap(draw, text, fnt, max_width):
    words, lines, line = text.split(), [], ''
    for word in words:
        trial = (line + ' ' + word).strip()
        if line and draw.textlength(trial, font=fnt) > max_width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines


def fit_font(draw, text, name, size, max_width, tracking=0, minimum=24):
    while size > minimum and text_width(draw, text, font(name, size), tracking) > max_width:
        size -= 2
    return font(name, size)


def glow(layer, radius=14, strength=0.55):
    """Soft bloom of a layer (computed at half resolution for speed)."""
    small = layer.resize((W // 2, H // 2), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius / 2))
    bloom = small.resize((W, H), Image.Resampling.BILINEAR)
    alpha = bloom.getchannel('A').point(lambda v: int(v * strength))
    bloom.putalpha(alpha)
    return bloom


# ---------------------------------------------------------------- backgrounds

@functools.lru_cache(maxsize=2)
def dark_background():
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    r = np.sqrt(((x - W * 0.5) / (W * 0.62)) ** 2 + ((y - H * 0.45) / (H * 0.75)) ** 2)
    v = np.clip(1 - r, 0, 1) ** 1.6
    warm = np.clip(1 - np.sqrt(((x - W * 0.18) / (W * 0.5)) ** 2 + ((y - H * 0.1) / (H * 0.6)) ** 2), 0, 1) ** 2
    base = np.stack([7 + 30 * v + 16 * warm, 7 + 27 * v + 11 * warm, 9 + 24 * v + 4 * warm], axis=-1)
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def backdrop_image(path):
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw).convert('RGB')
    image = ImageOps.fit(image, (int(W * 1.06), int(H * 1.06))).filter(ImageFilter.GaussianBlur(4))
    image = Image.eval(image, lambda v: int(v * 0.3))
    shade = dark_background().resize(image.size)
    return Image.blend(image, shade, 0.35)


def background_frame(base, t, seconds):
    """Slow push-in on the background so graphics never sit on a frozen frame."""
    z = 1 + 0.04 * ease_in_out(clamp(t / max(seconds, 0.1)))
    bw, bh = base.size
    cw, ch = bw / z, bh / z
    rect = ((bw - cw) / 2, (bh - ch) / 2, (bw + cw) / 2, (bh + ch) / 2)
    return base.transform((W, H), Image.Transform.EXTENT, rect, Image.Resampling.BILINEAR)


@functools.lru_cache(maxsize=1)
def grain_frames(count=6, sigma=3.2):
    rng = np.random.default_rng(7)
    return [rng.normal(0, sigma, (H, W, 1)).astype(np.int16) for _ in range(count)]


def finish(frame, n):
    arr = np.asarray(frame, dtype=np.int16) + grain_frames()[n % 6]
    return np.clip(arr, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------- graphic types

def draw_title(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    text, sub = spec['text'], spec.get('sub', '')
    a = ease_out(progress(t, 0.1, 1.4))
    size = 300 if len(text) <= 6 else 180
    big = fit_font(d, text, 'heavy', size, W * 0.85, tracking=int(30 * (1 - a)) + 10)
    tracking = 10 + 40 * (1 - a)
    y = H * 0.52
    shine = Image.new('RGBA', (W, H))
    centered(ImageDraw.Draw(shine), y, text, big, rgba(GOLD, a), tracking)
    layer.alpha_composite(glow(shine, 30, 0.6 * a))
    layer.alpha_composite(shine)
    if sub:
        s = progress(t, 0.9, 1.0)
        fnt = fit_font(d, sub, 'demi', 52, W * 0.8, tracking=8)
        centered(d, y + 110 + 12 * (1 - ease_out(s)), sub, fnt, rgba(WHITE, s), tracking=8)
        lw = 360 * ease_out(progress(t, 0.7, 1.0))
        d.line([(W / 2 - lw / 2, y + 40), (W / 2 + lw / 2, y + 40)], fill=rgba(GOLD, 0.9), width=3)


def draw_date(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    a = ease_out(progress(t, 0.15, 1.0))
    y = H * 0.5
    tracking = 6 + 22 * (1 - a)
    big = fit_font(d, spec['text'], 'demi', 112, W * 0.86, tracking=tracking)
    centered(d, y + 18 * (1 - a), spec['text'], big, rgba(WHITE, a), tracking)
    if spec.get('kicker'):
        k = progress(t, 0.0, 0.8)
        centered(d, y - 120, spec['kicker'], font('medium', 36), rgba(GOLD, k), tracking=14)
    lw = 300 * ease_out(progress(t, 0.4, 0.9))
    d.line([(W / 2 - lw / 2, y + 52), (W / 2 + lw / 2, y + 52)], fill=rgba(GOLD, 0.95), width=3)
    if spec.get('sub'):
        s = progress(t, 0.9, 0.8)
        fnt = fit_font(d, spec['sub'], 'regular', 48, W * 0.8)
        centered(d, y + 125 + 10 * (1 - ease_out(s)), spec['sub'], fnt, rgba(WHITE, 0.88 * s))


def format_number(value, decimals):
    return f'{value:,.{decimals}f}'


def draw_counter(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    color = color_of(spec)
    start, end = float(spec.get('from', 0)), float(spec['to'])
    decimals = int(spec.get('decimals', 0))
    count_time = float(spec.get('count', min(2.4, max(1.2, seconds * 0.5))))
    count_start = 0.25
    if spec.get('times'):                                     # land on the spoken number
        count_time = min(count_time, max(0.8, spec['times'][0] + 0.3))
        count_start = max(0.0, spec['times'][0] + 0.3 - count_time)
    p = 1 - (1 - progress(t, count_start, count_time)) ** 4
    value = start + (end - start) * p
    prefix, suffix = spec.get('prefix', ''), spec.get('suffix', '')
    big = font('heavy', spec.get('size', 210))
    small = font('demi', int(spec.get('size', 210) * 0.4))
    final = format_number(end, decimals)
    digit_w = max(d.textlength(c, font=big) for c in '0123456789')
    def cell(ch):
        return digit_w if ch.isdigit() else d.textlength(ch, font=big)
    number_w = sum(cell(c) for c in final)
    prefix_w = d.textlength(prefix, font=big) if prefix else 0
    suffix_w = d.textlength(suffix, font=small) if suffix else 0
    arrow_w = 150 if spec.get('arrow') else 0
    total = arrow_w + prefix_w + number_w + suffix_w
    x0 = (W - total) / 2
    base = H * 0.55
    appear = ease_out(progress(t, count_start - 0.3, 0.5))     # never a frozen "0" waiting for its cue
    shine = Image.new('RGBA', (W, H))
    sd = ImageDraw.Draw(shine)
    if spec.get('arrow'):
        ax, ay, s = x0 + 50, base - 75, 52
        pts = [(ax - s, ay - s * 0.6), (ax + s, ay - s * 0.6), (ax, ay + s * 0.9)] if spec['arrow'] == 'down' else \
              [(ax - s, ay + s * 0.6), (ax + s, ay + s * 0.6), (ax, ay - s * 0.9)]
        sd.polygon(pts, fill=rgba(color, appear))
    text = format_number(value, decimals)
    x = x0 + arrow_w + prefix_w + number_w - sum(cell(c) for c in text)   # grow leftwards, no jitter
    if prefix:
        sd.text((x - prefix_w, base), prefix, font=big, fill=rgba(color, appear), anchor='ls')
    for ch in text:
        w = cell(ch)
        sd.text((x + (w - d.textlength(ch, font=big)) / 2, base), ch, font=big, fill=rgba(color, appear), anchor='ls')
        x += w
    if suffix:
        sd.text((x0 + arrow_w + prefix_w + number_w + 6, base), suffix, font=small, fill=rgba(color, appear), anchor='ls')
    layer.alpha_composite(glow(shine, 26, 0.45))
    layer.alpha_composite(shine)
    if spec.get('kicker'):
        centered(d, base - 250, spec['kicker'], fit_font(d, spec['kicker'], 'medium', 36, W * 0.85, 10),
                 rgba(GOLD, progress(t, 0.0, 0.7)), tracking=10)
    if spec.get('label'):
        s = progress(t, 0.6, 0.8)
        lines = wrap(d, spec['label'], font('regular', 46), W * 0.7)
        for i, line in enumerate(lines[:2]):
            centered(d, base + 110 + i * 62 + 10 * (1 - ease_out(s)), line, font('regular', 46), rgba(WHITE, 0.9 * s))


@functools.lru_cache(maxsize=None)
def load_series(name):
    rows = list(csv.reader(open(SERIES_DIR / f'{name}.csv')))[1:]
    return [(datetime.date.fromisoformat(day), float(v)) for day, v in rows]


def month(value):
    return datetime.date.fromisoformat(value + '-01' if len(value) == 7 else value)


def draw_chart(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    color = color_of(spec, RED)
    data = [(day, v) for day, v in load_series(spec['series']) if month(spec['from']) <= day <= month(spec['to'])]
    if spec.get('rebase'):
        base_value = next(v for day, v in load_series(spec['series']) if day == month(spec['rebase']))
        data = [(day, v * 100 / base_value) for day, v in data]
    values = [v for _, v in data]
    lo = spec.get('ymin', math.floor(min(values) * 0.9))
    hi = spec.get('ymax', math.ceil(max(values) * 1.08))
    left, right, top, bottom = 230, W - 200, 250, 770
    t0, t1 = data[0][0].toordinal(), data[-1][0].toordinal()
    def px(day):
        return left + (right - left) * (day.toordinal() - t0) / max(t1 - t0, 1)
    def py(v):
        return bottom - (bottom - top) * (v - lo) / (hi - lo)
    unit, decimals = spec.get('unit', ''), int(spec.get('decimals', 0))
    g = ease_out(progress(t, 0.0, 0.7))
    # title block
    if spec.get('kicker'):
        draw_text(d, left, 150, spec['kicker'], font('medium', 30), rgba(GOLD, g), tracking=8)
    draw_text(d, left, 212, spec.get('title', ''), fit_font(d, spec.get('title', ''), 'demi', 58, right - left),
              rgba(WHITE, g))
    if spec.get('source'):
        draw_text(d, left, bottom + 92, spec['source'], font('regular', 24), rgba(GREY, g))
    # grid
    steps = spec.get('yticks') or [lo + (hi - lo) * k / 4 for k in range(5)]
    for v in steps:
        y = py(v)
        d.line([(left, y), (right, y)], fill=rgba(DIM, 0.55 * g), width=1)
        label = f'{v:,.{int(spec.get("tick_decimals", 0))}f}{unit}'
        d.text((left - 24, y), label, font=font('regular', 28), fill=rgba(GREY, g), anchor='rm')
    for year in range(data[0][0].year, data[-1][0].year + 2):
        day = datetime.date(year, 1, 1)
        if data[0][0] <= day <= data[-1][0]:
            x = px(day)
            d.line([(x, bottom), (x, bottom + 12)], fill=rgba(GREY, g), width=2)
        mid = datetime.date(year, 7, 1)
        if data[0][0] <= mid <= data[-1][0]:
            d.text((px(mid), bottom + 42), str(year), font=font('medium', 30), fill=rgba(GREY, g), anchor='mm')
    d.line([(left, bottom), (right, bottom)], fill=rgba(GREY, 0.8 * g), width=2)
    # the line draws itself
    draw_start = 0.5
    draw_time = float(spec.get('draw', max(2.5, min(seconds * 0.7, seconds - 1.5) - draw_start)))
    if spec.get('times'):                                     # finish drawing on the cue word
        draw_time = max(1.2, spec['times'][0] + 0.2 - draw_start)
    p = ease_in_out(progress(t, draw_start, draw_time))
    if p <= 0 and not spec.get('pre'):
        return
    start_ord = month(spec['pre']).toordinal() if spec.get('pre') else t0     # already drawn up to "pre"
    target = start_ord + (t1 - start_ord) * p
    points = []
    for (day, v), nxt in zip(data, data[1:] + [None]):
        if day.toordinal() <= target:
            points.append((px(day), py(v)))
            if nxt and nxt[0].toordinal() > target:            # interpolate the moving tip
                f = (target - day.toordinal()) / (nxt[0].toordinal() - day.toordinal())
                points.append((px(day) + (px(nxt[0]) - px(day)) * f, py(v) + (py(nxt[1]) - py(v)) * f))
    if len(points) < 2:
        return
    area = Image.new('RGBA', (W, H))
    ImageDraw.Draw(area).polygon(points + [(points[-1][0], bottom), (points[0][0], bottom)], fill=rgba(color, 0.16))
    layer.alpha_composite(area)
    stroke = Image.new('RGBA', (W, H))
    sd = ImageDraw.Draw(stroke)
    sd.line(points, fill=rgba(color, 1), width=6, joint='curve')
    tip = points[-1]
    sd.ellipse([tip[0] - 11, tip[1] - 11, tip[0] + 11, tip[1] + 11], fill=rgba(WHITE, 1))
    layer.alpha_composite(glow(stroke, 18, 0.8))
    layer.alpha_composite(stroke)
    current = lo + (bottom - tip[1]) / (bottom - top) * (hi - lo)
    readout = f'{current:,.{decimals}f}{unit}'
    fnt = font('demi', 40)
    tw = d.textlength(readout, font=fnt)
    bx = min(tip[0] + 22, right + 150 - tw)
    by = max(tip[1] - 70, top - 40)
    d.rounded_rectangle([bx - 14, by - 6, bx + tw + 14, by + 52], radius=10, fill=rgba((20, 19, 18), 0.85))
    d.text((bx, by + 23), readout, font=fnt, fill=rgba(WHITE, 1), anchor='lm')
    # annotations appear as the line reaches them
    for note in spec.get('annotations', []):
        day = month(note['date'])
        if day.toordinal() > target:
            continue
        a = progress(target - day.toordinal(), 0, (t1 - t0) * 0.06)
        v = min(data, key=lambda r: abs(r[0].toordinal() - day.toordinal()))[1]
        x, y = px(day), py(v)
        above = note.get('position', 'above') == 'above'
        y_label = max(top + 40, y - 150) if above else min(bottom - 30, y + 150)
        for k in range(int(abs(y - y_label) // 14)):                 # dashed leader
            ys = y - 18 - k * 14 if above else y + 18 + k * 14
            d.line([(x, ys), (x, ys - 7 if above else ys + 7)], fill=rgba(GOLD, 0.8 * a), width=2)
        d.ellipse([x - 9, y - 9, x + 9, y + 9], outline=rgba(GOLD, a), width=3)
        nf = font('demi', 32)
        lw = d.textlength(note['label'], font=nf)
        lx = min(max(x - lw / 2, left - 40), right + 140 - lw)
        ly = y_label - (8 if above else -28)
        d.rounded_rectangle([lx - 12, ly - 36, lx + lw + 12, ly + 12], radius=8, fill=rgba((16, 15, 14), 0.82 * a))
        d.text((lx, ly), note['label'], font=nf, fill=rgba(GOLD, a), anchor='ls')


def draw_quote(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    fnt = font('quote', spec.get('size', 66))
    lines = wrap(d, spec['text'], fnt, W * 0.7)
    line_h = fnt.size * 1.32
    block_h = line_h * len(lines)
    y0 = H * 0.43 - block_h / 2
    a = progress(t, 0.0, 0.6)
    first_x = W / 2 - d.textlength(lines[0], font=fnt) / 2
    d.text((first_x - 24, y0 + line_h * 0.8 + 10), '“', font=font('quote_mark', 240), fill=rgba(GOLD, 0.6 * a),
           anchor='rs')
    words = spec['text'].split()
    delay = float(spec.get('delay', 0.3))
    per_word = float(spec.get('reveal', max(0.5, min(0.36 * len(words), seconds * 0.8 - delay)))) / max(len(words), 1)
    n = 0
    starts = spec.get('word_times') or [delay + k * per_word for k in range(len(words))]
    for i, line in enumerate(lines):
        x = W / 2 - d.textlength(line, font=fnt) / 2
        y = y0 + line_h * (i + 0.8)
        for word in line.split():
            wa = progress(t, starts[min(n, len(starts) - 1)] - 0.05, 0.3)
            d.text((x, y + 8 * (1 - ease_out(wa))), word, font=fnt, fill=rgba(WHITE, wa), anchor='ls')
            x += d.textlength(word + ' ', font=fnt)
            n += 1
    s = progress(t, starts[-1] + 0.4, 0.7)
    y = y0 + block_h + 60
    if spec.get('who'):
        centered(d, y, '—  ' + spec['who'].upper(), fit_font(d, spec['who'], 'medium', 34, W * 0.75, 6),
                 rgba(GOLD, s), tracking=6)
    if spec.get('when'):
        centered(d, y + 52, spec['when'], font('regular', 30), rgba(GREY, s))


def bars_layout(n, has_source):
    """Label baselines, bar thickness and source-line position so n bars fit above SAFE_BOTTOM without the
    last bar or the source note reaching the subtitles (four bars used to run into both)."""
    first = 400 if n <= 4 else 360                                  # long lists start nearer the title
    source_y = SAFE_BOTTOM - 4 if has_source else None
    lowest = source_y - 40 if has_source else SAFE_BOTTOM - 10       # the last bar's bottom edge
    gap = 190 if n == 1 else min(190, (lowest - 92 - first) / (n - 1))
    thick = max(36, min(70, gap - 58))                              # room for the next label above each bar
    return [first + k * gap for k in range(n)], thick, source_y


def draw_bars(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    items = spec['items']
    g = ease_out(progress(t, 0.0, 0.6))
    left, right = 300, W - 360
    if spec.get('kicker'):
        draw_text(d, left, 190, spec['kicker'], font('medium', 30), rgba(GOLD, g), tracking=8)
    draw_text(d, left, 258, spec.get('title', ''), fit_font(d, spec.get('title', ''), 'demi', 58, right - left + 200),
              rgba(WHITE, g))
    peak = max(i['value'] for i in items)
    rows, thick, source_y = bars_layout(len(items), bool(spec.get('source')))
    step = float(spec.get('step', 0.8))
    for k, item in enumerate(items):
        y = rows[k]
        color = color_of(item, GOLD)
        cues = spec.get('times') or []
        if k < len(cues):
            begin = cues[k] - 0.2
        else:                                  # un-cued items follow the last cue in order
            begin = (cues[-1] - 0.2 + (k - len(cues) + 1) * step) if cues else 0.5 + k * step
        p = ease_out(progress(t, begin, 1.3))
        d.text((left, y), item['label'], font=font('medium', 36), fill=rgba(WHITE, progress(t, begin - 0.2, 0.5)),
               anchor='ls')
        length = (right - left) * item['value'] / peak * p
        if length > 2:
            bar = Image.new('RGBA', (W, H))
            ImageDraw.Draw(bar).rounded_rectangle([left, y + 22, left + length, y + 22 + thick], radius=8,
                                                  fill=rgba(color, 1))
            layer.alpha_composite(glow(bar, 16, 0.4))
            layer.alpha_composite(bar)
        label = item.get('display', f"{item['value']:,}")
        d.text((left + length + 24, y + 22 + thick / 2), label, font=font('heavy', 56),
               fill=rgba(color, progress(t, begin + 0.8, 0.5)), anchor='lm')
    if source_y:
        draw_text(d, left, source_y, spec['source'], font('regular', 24), rgba(GREY, g))


def draw_flow(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    nodes = spec['nodes']
    n = len(nodes)
    g = ease_out(progress(t, 0.0, 0.6))
    if spec.get('title'):
        centered(d, 190, spec['title'], font('medium', 34), rgba(GOLD, g), tracking=10)
    margin, gap = 110, 70
    box_w = (W - 2 * margin - gap * (n - 1)) / n
    box_h = 300
    top = H * 0.45 - box_h / 2
    step = float(spec.get('step', max(0.6, min(1.8, (seconds * 0.8 - 0.4) / n))))
    times = spec.get('times') if len(spec.get('times', [])) >= n else [0.3 + k * step for k in range(n)]
    for k, node in enumerate(nodes):
        x = margin + k * (box_w + gap)
        a = ease_out(progress(t, times[k] - 0.1, 0.6))
        if a <= 0:
            continue
        lift = 24 * (1 - a)
        highlight = k == spec.get('highlight')
        edge = RED if highlight else GOLD
        d.rounded_rectangle([x, top + lift, x + box_w, top + box_h + lift], radius=18,
                            fill=rgba((24, 22, 20), 0.92 * a), outline=rgba(edge, a), width=3)
        cx = x + box_w / 2
        d.ellipse([cx - 30, top + 34 + lift, cx + 30, top + 94 + lift], fill=rgba(edge, a))
        d.text((cx, top + 64 + lift), str(k + 1), font=font('heavy', 34), fill=rgba((20, 18, 16), a), anchor='mm')
        title_font = font('demi', 34)
        for i, line in enumerate(wrap(d, node['label'], title_font, box_w - 30)[:2]):
            centered(d, top + 150 + i * 42 + lift, line, title_font, rgba(WHITE, a), cx=cx)
        sub_font = font('regular', 26)
        for i, line in enumerate(wrap(d, node.get('sub', ''), sub_font, box_w - 36)[:3]):
            centered(d, top + 232 + i * 32 + lift, line, sub_font, rgba(GREY, a), cx=cx)
        if k:                                                    # arrow from the previous box
            p = ease_out(progress(t, times[k] - 0.35, 0.4))
            ax0, ax1, ay = x - gap + 10, x - 10, top + box_h / 2
            tip = ax0 + (ax1 - ax0) * p
            d.line([(ax0, ay), (tip, ay)], fill=rgba(GOLD, p), width=4)
            if p > 0.6:
                d.polygon([(tip, ay), (tip - 16, ay - 11), (tip - 16, ay + 11)], fill=rgba(GOLD, p))
    if spec.get('caption'):
        s = progress(t, times[-1] + 1.0, 0.8)
        centered(d, top + box_h + 130, spec['caption'], fit_font(d, spec['caption'], 'regular', 44, W * 0.8),
                 rgba(WHITE, 0.9 * s))


def bank_icon(draw, x, y, s, fill):
    """A classical bank building: pediment, columns, base."""
    draw.polygon([(x, y), (x + s / 2, y - s * 0.32), (x + s, y)], fill=fill)
    draw.rectangle([x + s * 0.04, y + s * 0.04, x + s * 0.96, y + s * 0.12], fill=fill)
    for c in range(4):
        cx = x + s * (0.14 + c * 0.24)
        draw.rectangle([cx, y + s * 0.18, cx + s * 0.1, y + s * 0.72], fill=fill)
    draw.rectangle([x, y + s * 0.78, x + s, y + s * 0.9], fill=fill)


def phone_icon(draw, x, y, s, fill):
    """A classic candy-bar handset: body, screen and a 3x4 keypad (screen and keys cut out)."""
    left, right, top = x + s * 0.19, x + s * 0.81, y - s * 0.32
    hole = (0, 0, 0, 0)
    draw.rounded_rectangle([left, top, right, y + s * 0.9], radius=s * 0.1, fill=fill)
    draw.rounded_rectangle([left + s * 0.07, top + s * 0.12, right - s * 0.07, top + s * 0.46], radius=s * 0.03, fill=hole)
    key_w = (right - left - s * 0.14) / 3
    for r in range(4):
        for c in range(3):
            cx, cy = left + s * 0.07 + (c + 0.5) * key_w, top + s * 0.62 + r * s * 0.15
            draw.ellipse([cx - s * 0.045, cy - s * 0.04, cx + s * 0.045, cy + s * 0.04], fill=hole)


ICONS = {'bank': bank_icon, 'phone': phone_icon}


def draw_icons(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    icon = ICONS[spec.get('icon', 'bank')]
    count, marked = int(spec['count']), int(spec['marked'])
    mark_color = color_of({'color': spec.get('marked_color', 'red')}, RED)
    g = ease_out(progress(t, 0.0, 0.6))
    if spec.get('title'):
        centered(d, 260, spec['title'], fit_font(d, spec['title'], 'demi', 58, W * 0.85), rgba(WHITE, g))
    per_row = min(count, int(spec.get('per_row', 13)))
    rows = math.ceil(count / per_row)
    size = min(float(spec.get('max_size', 110)), (W * 0.84) / per_row - 26)
    gap = size + 26
    y0 = H * 0.5 - rows * (size + 40) / 2 + size * 0.3
    step = float(spec.get('step', min(0.35, (seconds * 0.6 - 1.0) / max(marked, 1))))
    mark_start = 1.0
    if spec.get('times'):
        mark_start = spec['times'][0]
        if len(spec['times']) > 1:
            step = max(0.05, (spec['times'][1] - mark_start) / max(marked, 1))
    for k in range(count):
        row, col = divmod(k, per_row)
        in_row = min(per_row, count - row * per_row)
        x = W / 2 - in_row * gap / 2 + col * gap + 13
        y = y0 + row * (size + 40)
        a = ease_out(progress(t, 0.2 + k * 0.04, 0.4))
        m = progress(t, mark_start + k * step, 0.3) if k < marked else 0
        colour = tuple(int(WHITE[i] * (1 - m) * 0.55 + mark_color[i] * m) for i in range(3))
        icon(d, x, y, size, rgba(colour, a))
    if spec.get('label'):
        s = progress(t, mark_start + marked * step, 0.6)
        lines = wrap(d, spec['label'], font('regular', 46), W * 0.75)
        for i, line in enumerate(lines[:2]):
            centered(d, y0 + rows * (size + 40) + 70 + i * 60, line, font('regular', 46), rgba(WHITE, 0.9 * s))


def draw_statement(layer, spec, t, seconds):
    d = ImageDraw.Draw(layer)
    lines = spec['lines']
    big = spec.get('big', 0)
    step = float(spec.get('step', 0.7))
    sizes = [130 if i == big else 54 for i in range(len(lines))]
    heights = [s * 1.25 for s in sizes]
    y = H * 0.47 - sum(heights) / 2
    times = list(spec.get('times') or [0.2])          # fewer cue words than lines: the rest follow at a steady step
    while len(times) < len(lines):
        times.append(times[-1] + step)
    for i, line in enumerate(lines):
        a = ease_out(progress(t, times[i] - 0.1, 0.7))
        y += heights[i]
        name = 'heavy' if i == big else 'regular'
        fnt = fit_font(d, line, name, sizes[i], W * 0.86, tracking=4 if i == big else 0)
        colour = color_of(spec, GOLD) if i == big else WHITE
        centered(d, y - 6 + 14 * (1 - a), line, fnt, rgba(colour, a), tracking=4 if i == big else 0)


def draw_chapter(layer, spec, t, seconds):
    """Full-screen chapter card: "CHAPTER II" in gold, the title in Optima, a gold rule; fades out before the cut."""
    d = ImageDraw.Draw(layer)
    out = 1 - progress(t, seconds - 1.1, 0.7)
    k = progress(t, 0.15, 0.8) * out
    centered(d, H * 0.43, spec['kicker'], font('medium', 34), rgba(GOLD, k), tracking=14)
    a = ease_out(progress(t, 0.35, 1.0))
    big = fit_font(d, spec['text'], 'serif', 96, W * 0.85, tracking=2)
    centered(d, H * 0.53 + 14 * (1 - a), spec['text'], big, rgba(WHITE, a * out), tracking=2 + 10 * (1 - a))
    lw = 260 * ease_out(progress(t, 0.7, 0.9))
    d.line([(W / 2 - lw / 2, H * 0.575), (W / 2 + lw / 2, H * 0.575)], fill=rgba(GOLD, 0.95 * out), width=3)


def verdict_layout(n_claim, n_note):
    """Baselines for a verdict card, as one block centred on the frame but kept above SAFE_BOTTOM, so a
    two-line claim with a two-line note never runs into the burned-in subtitles."""
    kicker_to_claim, claim_step, claim_to_stamp, stamp_to_note, note_step = 125, 92, 102, 320, 56
    span = kicker_to_claim + claim_step * (n_claim - 1) + claim_to_stamp + \
        (stamp_to_note + note_step * (n_note - 1) if n_note else 260)       # 260: the stamp's own height
    kicker = min(H * 0.47 - span / 2, SAFE_BOTTOM - span)
    kicker = max(kicker, SAFE_TOP)
    claim = [kicker + kicker_to_claim + i * claim_step for i in range(n_claim)]
    stamp = claim[-1] + claim_to_stamp
    notes = [stamp + stamp_to_note + i * note_step for i in range(n_note)]
    return kicker, claim, stamp, notes


def draw_verdict(layer, spec, t, seconds):
    """A popular claim, then a rubber-stamp verdict (e.g. MYTH, TRUE, NO EVIDENCE) and a one-line reason.
    sync: [word that shows the claim, word that stamps the verdict]."""
    d = ImageDraw.Draw(layer)
    times = spec.get('times') or []
    t_claim = times[0] if times else 0.2
    t_stamp = times[1] if len(times) > 1 else max(1.2, seconds * 0.45)
    fnt, note_font = font('serif', 74), font('regular', 42)
    lines = wrap(d, '“' + spec['claim'] + '”', fnt, W * 0.74)[:3]
    notes = wrap(d, spec['note'], note_font, W * 0.72)[:2] if spec.get('note') else []
    y_kicker, y_claim, y_stamp, y_notes = verdict_layout(len(lines), len(notes))
    a = ease_out(progress(t, t_claim - 0.1, 0.7))
    k = ease_out(progress(t, 0.1, 0.6))                 # the kicker opens the shot ("Explanation one: ...")
    centered(d, y_kicker, spec.get('kicker', 'THE CLAIM'), font('medium', 34), rgba(GOLD, k), tracking=14)
    for y, line in zip(y_claim, lines):
        centered(d, y + 12 * (1 - a), line, fnt, rgba(WHITE, a))
    colour = color_of(spec, RED)
    s = progress(t, t_stamp, 0.35)
    if s > 0:
        label = spec['verdict'].upper()
        stamp_font = font('heavy', 80)
        tw = text_width(d, label, stamp_font, tracking=8)
        pad = 42
        stamp = Image.new('RGBA', (int(tw + pad * 2 + 20), 200))
        sd = ImageDraw.Draw(stamp)
        sd.rounded_rectangle([10, 10, stamp.width - 10, 190], radius=18, outline=rgba(colour, 1), width=9)
        draw_text(sd, pad + 10, 138, label, stamp_font, rgba(colour, 1), tracking=8)
        scale = 1.35 - 0.35 * ease_out(s)
        stamp = stamp.resize((int(stamp.width * scale), int(stamp.height * scale)), Image.Resampling.BICUBIC)
        stamp = stamp.rotate(float(spec.get('tilt', -5)), resample=Image.Resampling.BICUBIC, expand=True)
        stamp.putalpha(Image.eval(stamp.getchannel('A'), lambda v: int(v * min(1.0, s * 1.6))))
        layer.alpha_composite(stamp, (int(W / 2 - stamp.width / 2), int(y_stamp)))   # y_stamp: its top edge
    if notes:
        n = progress(t, t_stamp + 0.6, 0.7)
        for y, line in zip(y_notes, notes):
            centered(d, y + 10 * (1 - ease_out(n)), line, note_font, rgba(WHITE, 0.88 * n))


LCD_BG, LCD_INK = (150, 176, 118), (38, 50, 34)


@functools.lru_cache(maxsize=8)
def snake_path(steps, cols=20, rows=11, seed=3):
    """Deterministic Snake run: a greedy snake chases food around a grid; returns its body and food per step."""
    rng = np.random.default_rng(seed)
    body = [(6 - k, rows // 2) for k in range(5)]
    direction = (1, 0)
    def new_food():
        while True:
            f = (int(rng.integers(1, cols - 1)), int(rng.integers(1, rows - 1)))
            if f not in body:
                return f
    food, score, states = new_food(), 0, []
    for _ in range(steps + 1):
        states.append((tuple(body), food, score))
        hx, hy = body[0]
        options = [direction, (direction[1], direction[0]), (-direction[1], -direction[0])]
        def cost(dv):
            nx, ny = hx + dv[0], hy + dv[1]
            if not (0 <= nx < cols and 0 <= ny < rows) or (nx, ny) in body[:-1]:
                return 1e9
            return abs(nx - food[0]) + abs(ny - food[1]) + (0 if dv == direction else 0.5)
        direction = min(options, key=cost)
        head = (hx + direction[0], hy + direction[1])
        body.insert(0, head)
        if head == food:
            score += 7
            food = new_food()
        else:
            body.pop()
    return states


def draw_snake(layer, spec, t, seconds):
    """An original illustration of the classic Snake game on a monochrome phone LCD."""
    d = ImageDraw.Draw(layer)
    cols, rows, cell = 20, 11, 40
    sw, sh = cols * cell, rows * cell + 70
    x0, y0 = (W - sw) / 2, H * 0.44 - sh / 2
    a = ease_out(progress(t, 0.0, 0.6))
    d.rounded_rectangle([x0 - 60, y0 - 60, x0 + sw + 60, y0 + sh + 60], radius=46, fill=rgba((28, 30, 34), a),
                        outline=rgba((70, 72, 78), a), width=4)
    d.rectangle([x0, y0, x0 + sw, y0 + sh], fill=rgba(LCD_BG, a))
    step_time = float(spec.get('step', 0.11))
    states = snake_path(int(seconds / step_time) + 2)
    body, food, score = states[min(int(t / step_time), len(states) - 1)]
    draw_text(d, x0 + 18, y0 + 50, f'{score:04d}', font('demi', 40), rgba(LCD_INK, a), tracking=6)
    gy = y0 + 70
    d.rectangle([x0 + 6, gy - 6, x0 + sw - 6, gy - 2], fill=rgba(LCD_INK, a))
    for (cx, cy) in body:
        d.rectangle([x0 + cx * cell + 2, gy + cy * cell + 2, x0 + (cx + 1) * cell - 2, gy + (cy + 1) * cell - 2],
                    fill=rgba(LCD_INK, a))
    fx, fy = food
    m = cell / 2
    d.ellipse([x0 + fx * cell + m - 9, gy + fy * cell + m - 9, x0 + fx * cell + m + 9, gy + fy * cell + m + 9],
              fill=rgba(LCD_INK, a))
    if spec.get('label'):
        s = progress(t, 0.8, 0.8)
        centered(d, y0 + sh + 140, spec['label'], fit_font(d, spec['label'], 'regular', 44, W * 0.8),
                 rgba(WHITE, 0.88 * s))


PORTRAIT_BOX = (int(W * 0.40), int(H * 0.74))   # the photo never reaches the subtitle band
PORTRAIT_ZOOM = 1.05


@functools.lru_cache(maxsize=4)
def portrait_photo(path):
    """The photo at its largest on-screen size (plus room for the push-in), and its soft shadow."""
    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw).convert('RGB')
    bw, bh = PORTRAIT_BOX
    scale = min(bw / image.width, bh / image.height, 2.2)
    size = (round(image.width * scale), round(image.height * scale))
    big = image.resize((round(size[0] * PORTRAIT_ZOOM), round(size[1] * PORTRAIT_ZOOM)), Image.Resampling.LANCZOS)
    pad = 60
    shadow = Image.new('L', (size[0] + 2 * pad, size[1] + 2 * pad), 0)
    ImageDraw.Draw(shadow).rectangle([pad + 10, pad + 16, pad + size[0] + 10, pad + size[1] + 16], fill=200)
    return big, size, shadow.filter(ImageFilter.GaussianBlur(22)), pad


def draw_portrait(layer, spec, t, seconds):
    """Who's who: the real photo, framed and sharp, beside the person's name and role.

    {"type": "portrait", "name": "JORMA OLLILA", "role": "...", "kicker": "1992", "caption": "Pictured in 1972",
     "side": "left"}; studio.py adds "photo" (the downloaded picture, cropped by "crop")."""
    d = ImageDraw.Draw(layer)
    big, (pw, ph), shadow, pad = portrait_photo(spec['photo'])
    a = ease_out(progress(t, 0.0, 0.8))
    left = spec.get('side', 'left') == 'left'
    cx = W * (0.29 if left else 0.71)
    x, y = int(cx - pw / 2), int(H * 0.46 - ph / 2 + 24 * (1 - a))
    z = 1 + (PORTRAIT_ZOOM - 1) * ease_in_out(clamp(t / max(seconds, 0.1)))   # slow push-in inside the frame
    cw, ch = big.width / z, big.height / z
    fy = float(spec.get('focus_y', 0.4))                                       # faces sit high in portraits
    top = (big.height - ch) * fy
    view = big.transform((pw, ph), Image.Transform.EXTENT,
                         ((big.width - cw) / 2, top, (big.width + cw) / 2, top + ch), Image.Resampling.BICUBIC)
    layer.paste((0, 0, 0, int(170 * a)), (x - pad, y - pad), shadow)
    photo = view.convert('RGBA')
    photo.putalpha(int(255 * a))
    layer.alpha_composite(photo, (x, y))
    d.rectangle([x - 2, y - 2, x + pw + 1, y + ph + 1], outline=rgba(GOLD, 0.9 * a), width=3)
    # the text column
    tx = W * 0.54 if left else W * 0.07
    width = W * 0.39
    ty = H * 0.46 - 40
    if spec.get('kicker'):
        k = progress(t, 0.3, 0.8)
        draw_text(d, tx, ty - 100, spec['kicker'], font('medium', 36), rgba(GOLD, k), tracking=12)
    n = ease_out(progress(t, 0.45, 0.9))
    name = fit_font(d, spec['name'], 'demi', 92, width, tracking=4)
    draw_text(d, tx - 30 * (1 - n), ty, spec['name'], name, rgba(WHITE, n), tracking=4)
    line = 260 * ease_out(progress(t, 0.8, 0.8))
    d.line([(tx, ty + 36), (tx + line, ty + 36)], fill=rgba(GOLD, 0.95), width=3)
    r = progress(t, 1.1, 0.8)
    lines = wrap(d, spec.get('role', ''), font('regular', 46), width)
    for i, text in enumerate(lines):
        draw_text(d, tx, ty + 108 + 60 * i + 10 * (1 - ease_out(r)), text, font('regular', 46), rgba(WHITE, 0.9 * r))
    if spec.get('caption'):
        c = progress(t, 1.5, 0.8)
        draw_text(d, tx, ty + 108 + 60 * len(lines) + 40, spec['caption'], font('regular', 32), rgba(GREY, c))


def draw_scene(layer, spec, t, seconds):
    """An original animated cartoon scene (scenes.py): an illustrated, labelled reconstruction with moving people."""
    import scenes
    scenes.draw(layer, spec, t, seconds)


DRAW = dict(title=draw_title, chapter=draw_chapter, date=draw_date, counter=draw_counter, chart=draw_chart, quote=draw_quote,
            bars=draw_bars, flow=draw_flow, icons=draw_icons, statement=draw_statement, verdict=draw_verdict,
            snake=draw_snake, portrait=draw_portrait, scene=draw_scene)


def frame(spec, t, seconds, base):
    canvas = background_frame(base, t, seconds).convert('RGBA')
    layer = Image.new('RGBA', (W, H))
    DRAW[spec['type']](layer, spec, t, seconds)
    canvas.alpha_composite(layer)
    return canvas.convert('RGB')


def still(spec, seconds, out, backdrop=None):
    """The fully built graphic (for review sheets and checks)."""
    base = backdrop_image(backdrop) if backdrop else dark_background()
    frame(spec, max(seconds - 0.2, 0), seconds, base).save(out, quality=90)
    return out


def render(spec, out, seconds, backdrop=None, opts=None):
    """Encode the animated graphic. opts (from the render plan): the intermediate encoder, how many threads draw frames
    (drawing is deterministic: threaded frames are byte-identical) and ffmpeg filter-thread arguments."""
    import time
    import encoding
    import lifecycle
    opts = opts or {}
    encoder = opts.get('encoder') or encoding.LEGACY_INTERMEDIATE
    base = backdrop_image(backdrop) if backdrop else dark_background()
    frames = round(seconds * FPS)
    started = time.time()
    proc = lifecycle.start([settings.get().ffmpeg, '-v', 'error', '-y', *opts.get('filter_args', ()), '-f', 'rawvideo',
                            '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-', '-frames:v', str(frames),
                            *encoder.args(), str(out)], stdin=subprocess.PIPE)
    encoding.feed(proc, lambda n: finish(frame(spec, n / FPS, seconds, base), n).tobytes(), frames,
                  opts.get('frame_threads', 1))
    if lifecycle.finish(proc, settings.ffmpeg_timeout(seconds), f'encoding graphic {out}'):
        raise RuntimeError(f'ffmpeg failed rendering graphic {out}')
    encoding.log_encode('shot', encoder, seconds, started)
    return out
