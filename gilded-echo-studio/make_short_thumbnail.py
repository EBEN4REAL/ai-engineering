"""Make a 1080x1920 YouTube Shorts thumbnail: big bold text on top, photo below.

The photo fills the lower part of the frame (--panel, as a fraction of the height)
and melts into a blurred, darkened copy of itself behind the text. Use --panel 1
for a full-bleed photo with a dark fade behind the text.

Text lines go top to bottom. --gold picks the lines drawn in gold, --big the
lines drawn extra large. A small gold kicker can sit above the text.
The bottom quarter stays free of text: YouTube lays the title over it.
"""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import settings
from make_thumbnail import GOLD, WHITE, FONT, cover, grade, zoom_in

W, H = 1080, 1920
MARGIN = 64
KICKER_FONT = settings.font_file('demi')  # Avenir Next Demi Bold on a Mac, as in the Shorts header


def vertical_fade(height, start, end, top_alpha, bottom_alpha):
    """L mask of the full frame: top_alpha above start, easing to bottom_alpha at end."""
    mask = Image.new('L', (W, H), top_alpha)
    span = max(1, end - start)
    for y in range(start, H):
        t = min(1.0, (y - start) / span)
        t = t * t * (3 - 2 * t)  # smoothstep
        mask.paste(int(top_alpha + (bottom_alpha - top_alpha) * t), (0, y, W, y + 1))
    return mask


def background(painting, panel, focus):
    panel_h = int(H * panel)
    canvas = cover(painting, (W, H), focus).filter(ImageFilter.GaussianBlur(34))
    canvas = Image.eval(canvas, lambda v: int(v * 0.32))
    sharp = cover(painting, (W, panel_h), focus)
    blend = Image.new('L', (W, panel_h), 255)
    edge = min(320, panel_h // 3) if panel < 1 else 0
    for y in range(edge):  # soft top edge so the photo melts into the blurred backdrop
        blend.paste(int(255 * (y / edge) ** 1.4), (0, y, W, y + 1))
    canvas.paste(sharp, (0, H - panel_h), blend)
    return canvas, H - panel_h


def fit_size(lines, big, scale_big, max_width):
    size = 230
    while size > 50:
        font = ImageFont.truetype(FONT, size)
        big_font = ImageFont.truetype(FONT, int(size * scale_big))
        widths = [(big_font if i in big else font).getlength(line) for i, line in enumerate(lines)]
        if max(widths) <= max_width:
            return size
        size -= 4
    return size


def draw_text(canvas, lines, gold, big, center_y, kicker, scale_big=1.7):
    size = fit_size(lines, big, scale_big, W - 2 * MARGIN)
    fonts = [ImageFont.truetype(FONT, int(size * scale_big) if i in big else size) for i in range(len(lines))]
    heights = [f.getbbox(line)[3] - f.getbbox(line)[1] for f, line in zip(fonts, lines)]
    gap = int(size * 0.16)
    block = sum(heights) + gap * (len(lines) - 1)
    kicker_text = ' '.join(kicker.upper())  # letter-spaced, like the Shorts header
    for kicker_size in range(44, 26, -2):
        kicker_font = ImageFont.truetype(KICKER_FONT[0], kicker_size, index=KICKER_FONT[1])
        if kicker_font.getlength(kicker_text) <= W - 2 * MARGIN:
            break
    kicker_h = kicker_size + 34 if kicker else 0
    # Centre the block on center_y, but keep it clear of the top edge.
    top = max(130, int(center_y - (block + kicker_h) / 2)) + kicker_h

    shadow = Image.new('L', (W, H))
    shadow_draw = ImageDraw.Draw(shadow)
    draw = ImageDraw.Draw(canvas)
    placed = []
    y = top
    for font, line, h in zip(fonts, lines, heights):
        x = (W - font.getlength(line)) / 2
        y_draw = y - font.getbbox(line)[1]
        placed.append((x, y_draw, font, line))
        shadow_draw.text((x + 6, y_draw + 10), line, font=font, fill=220)
        y += h + gap
    canvas.paste((0, 0, 0), mask=shadow.filter(ImageFilter.GaussianBlur(14)))
    for i, (x, y_draw, font, line) in enumerate(placed):
        draw.text((x, y_draw), line, font=font, fill=GOLD if i in gold else WHITE,
                  stroke_width=max(5, font.size // 20), stroke_fill=(0, 0, 0))

    if kicker:
        x = (W - kicker_font.getlength(kicker_text)) / 2
        draw.text((x, top - kicker_h), kicker_text, font=kicker_font, fill=GOLD,
                  stroke_width=3, stroke_fill=(0, 0, 0))


def thumbnail(source, output, lines, gold, big, kicker, panel, focus, zoom, text_y):
    painting = grade(Image.open(source).convert('RGB'))
    if zoom > 1:
        painting, focus = zoom_in(painting, zoom, focus), (0.5, 0.5)
    canvas, panel_top = background(painting, panel, focus)
    # Darken behind the text, and a little at the bottom where YouTube puts the title.
    fade_end = int(H * text_y) + 520
    canvas.paste((0, 0, 0), mask=vertical_fade(H, max(0, fade_end - 700), fade_end, 170, 0))
    canvas.paste((0, 0, 0), mask=vertical_fade(H, int(H * 0.72), H, 0, 150))
    vignette = Image.new('L', (W, H), 0)
    ImageDraw.Draw(vignette).rectangle([0, 0, W, H], outline=150, width=50)
    canvas.paste((0, 0, 0), mask=vignette.filter(ImageFilter.GaussianBlur(70)))
    draw_text(canvas, lines, set(gold), set(big), int(H * text_y), kicker)
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, quality=90, optimize=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='photo or video frame')
    parser.add_argument('output', type=Path, help='thumbnail .jpg to write (YouTube limit: 2 MB)')
    parser.add_argument('lines', nargs='+', help='text lines, top to bottom')
    parser.add_argument('--gold', type=int, nargs='*', default=[], help='line indexes drawn in gold')
    parser.add_argument('--big', type=int, nargs='*', default=[], help='line indexes drawn extra large')
    parser.add_argument('--kicker', default='', help='small gold line above the text')
    parser.add_argument('--panel', type=float, default=0.68, help='photo height as a fraction of the frame (1 = full bleed)')
    parser.add_argument('--focus', type=float, nargs=2, default=(0.5, 0.5), metavar=('X', 'Y'),
                        help='point to keep in view, as fractions of width and height')
    parser.add_argument('--zoom', type=float, default=1.0, help='crop in around the focus point first')
    parser.add_argument('--text-y', type=float, default=0.2, help='vertical centre of the text block (fraction of height)')
    args = parser.parse_args()
    out = thumbnail(args.source, args.output, [l.upper() for l in args.lines], args.gold, args.big,
                    args.kicker, args.panel, tuple(args.focus), args.zoom, args.text_y)
    print(f'{out} ({out.stat().st_size / 1e6:.2f} MB)')


if __name__ == '__main__':
    main()
