"""Small, labelled visual comparisons; never synthesize missing source strokes."""

import base64
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


FONT = Path(__file__).resolve().parent / 'artifacts/font/NotoSerifTangut-Regular.ttf'


def _data_url(image):
    stream = io.BytesIO()
    image.convert('RGB').save(stream, 'JPEG', quality=88)
    return 'data:image/jpeg;base64,' + base64.b64encode(stream.getvalue()).decode('ascii')


def comparison_images(image, glyphs, targets, by_glyph):
    """Return an original overview and up to six rows of source/reference pairs."""
    selected = [glyph for glyph in glyphs if glyph['index'] in targets]
    cell, row_height = 166, 180
    sheet = Image.new('RGB', (cell * 5, 28 + row_height * len(selected)), 'white')
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(FONT), 118)
    for column, title in enumerate(('SOURCE', 'CONTRAST', 'C1', 'C2', 'C3')):
        draw.text((column * cell + 8, 8), title, fill='black')
    overview = image.copy().convert('RGB')
    overview.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    marking = ImageDraw.Draw(overview)
    sx, sy = overview.width / image.width, overview.height / image.height
    for line, glyph in enumerate(selected):
        box = glyph['snapshot']['bbox_xyxy']
        if (not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box)
                or not 0 <= box[0] < box[2] <= image.width or not 0 <= box[1] < box[3] <= image.height):
            raise ValueError('字框超出原图，请重新识别。')
        index, y = glyph['index'], 28 + line * row_height
        crop = image.crop(box).convert('RGB')
        contrast = ImageOps.autocontrast(ImageOps.grayscale(crop), cutoff=1)
        # Contrast adjustment is a view of existing pixels, not a reconstruction.
        for column, source in enumerate((crop, contrast)):
            tile = ImageOps.contain(source, (148, 142), Image.Resampling.LANCZOS)
            sheet.paste(tile, (column * cell + (cell - tile.width) // 2, y + 28 + (142 - tile.height) // 2))
            draw.text((column * cell + 8, y + 5), f'G{index} ' + ('original' if column == 0 else 'contrast'), fill='black')
        for rank, candidate in enumerate(by_glyph[index], 1):
            x = (rank + 1) * cell
            draw.text((x + 5, y + 5), candidate['id'], fill='black')
            draw.text((x + cell // 2, y + 36), candidate['character'], font=font, anchor='mt', fill='black')
            draw.text((x + 8, y + 158), candidate['unicode'], fill='black')
        draw.line((0, y + row_height - 1, sheet.width, y + row_height - 1), fill='#dddddd')
        scaled = [box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy]
        marking.rectangle(scaled, outline='#ffcc00', width=2)
        marking.text((scaled[0] + 2, scaled[1] + 2), f'G{index}', fill='white', stroke_width=1, stroke_fill='black')
    return [_data_url(overview), _data_url(sheet)]
