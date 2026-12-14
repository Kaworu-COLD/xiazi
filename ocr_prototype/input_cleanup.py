"""Conservative input-only correction; training pixels and labels are untouched."""

import cv2
import numpy as np
from PIL import Image


ADAPTER = "paper_plane_illumination_remote_specks_v2"


def clean_paper(image):
    """Level a smooth paper shadow and remove only very distant isolated pixels.

    Input must already be grayscale with dark ink on a light background.
    Relief and incised object photos must not use this paper-specific adapter.
    """
    array = np.asarray(image.convert("L"))
    info = {"adapter": ADAPTER, "applied": False,
            "illumination_corrected": False, "speck_pixels_removed": 0}
    if min(array.shape) < 16:
        return image, info

    # A high percentile in large cells estimates paper, not individual strokes.
    # A fixed 4x4 grid avoids treating fine Tangut strokes as illumination.
    rows = np.array_split(array, 4, axis=0)
    paper = np.array([[np.percentile(cell, 90) for cell in np.array_split(row, 4, axis=1)]
                      for row in rows], dtype=np.float32)
    spread = float(np.percentile(paper, 90) - np.percentile(paper, 10))
    if spread >= 30 and float(paper.min()) >= 70:
        positions, values, top = [], [], 0
        for row in rows:
            left = 0
            for cell in np.array_split(row, 4, axis=1):
                ys, xs = np.where(cell >= np.percentile(cell, 90))
                positions.append(((left + xs.mean()) / image.width,
                                  (top + ys.mean()) / image.height, 1.))
                values.append(float(cell[ys, xs].mean()))
                left += cell.shape[1]
            top += row.shape[0]
        positions, values = np.asarray(positions), np.asarray(values)
        plane = np.linalg.lstsq(positions, values, rcond=None)[0]
        residual = float(np.percentile(np.abs(positions @ plane - values), 90))
        # Extrapolate the fitted paper plane to the edges. Clamping a resized
        # coarse grid would leave a dark rim that normalization treats as ink.
        plane = plane.astype(np.float32)
        xx = np.arange(image.width, dtype=np.float32)[None] / image.width
        yy = np.arange(image.height, dtype=np.float32)[:, None] / image.height
        background = plane[0] * xx + plane[1] * yy + plane[2]
        if residual <= max(4., spread * .05) and background.min() >= 60 and background.max() <= 280:
            array = np.clip(array.astype(np.float32) * 255 / background, 0, 255).astype(np.uint8)
            info["illumination_corrected"] = True

    # Never prune nearby detached strokes or re-threshold the glyph itself.
    # This targets a few camera/scan specks far outside the entire ink body.
    low, high = np.percentile(array, [5, 90])
    if high - low >= 1 and array.size <= 1_000_000:
        mask = (array.astype(np.float32) < low + (high - low) * 180 / 255).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        mass = int(mask.sum())
        core = stats[1:][stats[1:, cv2.CC_STAT_AREA] >= max(4, mass * .001)]
        if len(core) and core[:, cv2.CC_STAT_AREA].sum() >= mass * .98:
            x0, y0 = core[:, :2].min(0)
            x1 = (core[:, 0] + core[:, 2]).max()
            y1 = (core[:, 1] + core[:, 3]).max()
            margin = max(3, max(x1 - x0, y1 - y0) * .25)
            remove = np.zeros(count, dtype=bool)
            for index, (x, y, width, height, area) in enumerate(stats[1:], 1):
                remote = (x + width < x0 - margin or x > x1 + margin
                          or y + height < y0 - margin or y > y1 + margin)
                if remote and area <= max(1, int(mass * .0005)):
                    remove[index] = True
            removed = int(stats[remove, cv2.CC_STAT_AREA].sum())
            if 0 < removed <= min(16, mass * .005):
                array = array.copy()
                array[remove[labels]] = 255
                info["speck_pixels_removed"] = removed
    if not info["illumination_corrected"] and not info["speck_pixels_removed"]:
        return image, info
    info["applied"] = True
    return Image.fromarray(array), info
