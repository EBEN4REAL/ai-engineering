"""Make a 1280x720 YouTube thumbnail: painting + big bold text on the left.

Layouts:
  right  sharp painting on the right, blurred/darkened copy behind the text
         (best for portrait-shaped paintings)
  full   painting fills the frame, darkened towards the left for the text

Text lines go top to bottom; lines from --highlight onwards are drawn in gold.
Keeps the bottom-right corner clear (YouTube puts the duration badge there).
"""
import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

import settings

W, H = 1280, 720
FONT = settings.font_file('impact')[0]      # Impact on a Mac; GILDED_ECHO_FONT_DIR/impact.ttf elsewhere
WHITE, GOLD = (255, 255, 255), (255, 196, 46)


def cover(image, size, focus):
    """Crop to fill size, keeping the focus point (fractions 0-1) in view."""
    return ImageOps.fit(image, size, Image.Resampling.LANCZOS, centering=focus)


def grade(image):
    image = ImageEnhance.Contrast(image).enhance(1.15)
    return ImageEnhance.Color(image).enhance(1.15)


def left_shade(strength, width_fraction):
    """Black overlay mask: strongest at the left edge, fading out to the right."""
    mask = Image.new('L', (W, H))
    fade = int(W * width_fraction)
    for x in range(fade):
        mask.paste(int(strength * (1 - x / fade) ** 1.3), (x, 0, x + 1, H))
    return mask


def draw_text(canvas, lines, highlight, max_width, left=56):
    size = 150
    while size > 40:
        font = ImageFont.truetype(FONT, size)
        if max(font.getlength(line) for line in lines) <= max_width:
            break
        size -= 4
    line_height = int(size * 1.02)
    top = (H - line_height * len(lines)) // 2 - 10
    shadow = Image.new('L', (W, H))
    shadow_draw = ImageDraw.Draw(shadow)
    for i, line in enumerate(lines):
        shadow_draw.text((left + 6, top + i * line_height + 8), line, font=font, fill=200)
    canvas.paste((0, 0, 0), mask=shadow.filter(ImageFilter.GaussianBlur(10)))
    draw = ImageDraw.Draw(canvas)
    for i, line in enumerate(lines):
        color = GOLD if i >= highlight else WHITE
        draw.text((left, top + i * line_height), line, font=font, fill=color,
                  stroke_width=max(4, size // 22), stroke_fill=(0, 0, 0))


def zoom_in(image, factor, focus):
    """Crop to 1/factor of the image around the focus point."""
    if factor <= 1:
        return image
    w, h = int(image.width / factor), int(image.height / factor)
    x = min(max(int(image.width * focus[0] - w / 2), 0), image.width - w)
    y = min(max(int(image.height * focus[1] - h / 2), 0), image.height - h)
    return image.crop((x, y, x + w, y + h))


def thumbnail(source, output, lines, highlight, layout, focus, zoom=1.0):
    painting = grade(ImageOps.exif_transpose(Image.open(source)).convert('RGB'))
    if zoom > 1:
        painting, focus = zoom_in(painting, zoom, focus), (0.5, 0.5)
    if layout == 'right':
        panel_w = 760
        canvas = cover(painting, (W, H), focus).filter(ImageFilter.GaussianBlur(28))
        canvas = ImageEnhance.Brightness(canvas).enhance(0.35)
        panel = cover(painting, (panel_w, H), focus)
        blend = Image.new('L', (panel_w, H), 255)
        for x in range(140):  # soft left edge so the panel melts into the background
            blend.paste(int(255 * x / 140), (x, 0, x + 1, H))
        canvas.paste(panel, (W - panel_w, 0), blend)
        text_width = W - panel_w + 60
    else:
        canvas = cover(painting, (W, H), focus)
        canvas.paste((0, 0, 0), mask=left_shade(215, 0.7))
        text_width = int(W * 0.55)
    vignette = Image.new('L', (W, H), 0)
    ImageDraw.Draw(vignette).rectangle([0, 0, W, H], outline=150, width=40)
    canvas.paste((0, 0, 0), mask=vignette.filter(ImageFilter.GaussianBlur(60)))
    draw_text(canvas, lines, highlight, text_width)
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, quality=92)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='painting or photo')
    parser.add_argument('output', type=Path, help='thumbnail .jpg to write')
    parser.add_argument('lines', nargs='+', help='text lines, top to bottom (keep it to 2-4 words)')
    parser.add_argument('--highlight', type=int, default=1, help='first line index drawn in gold')
    parser.add_argument('--layout', choices=['right', 'full'], default='full')
    parser.add_argument('--focus', type=float, nargs=2, default=(0.5, 0.5), metavar=('X', 'Y'),
                        help='point to keep in view, as fractions of width and height')
    parser.add_argument('--zoom', type=float, default=1.0, help='crop in around the focus point first (e.g. 1.5)')
    args = parser.parse_args()
    out = thumbnail(args.source, args.output, [l.upper() for l in args.lines], args.highlight, args.layout, args.focus, args.zoom)
    print(f'{out} ({out.stat().st_size / 1e6:.2f} MB)')


if __name__ == '__main__':
    main()
