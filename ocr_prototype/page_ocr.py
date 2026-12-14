"""Adaptive segmentation of text pages, relief photos and stone incisions."""

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_CHARACTERS = 2048
DETECTION_EDGE = 2400


def runs(occupied, gap=0):
    positions = np.flatnonzero(occupied)
    if not len(positions):
        return []
    cuts = np.flatnonzero(np.diff(positions) > gap + 1) + 1
    return [(int(part[0]), int(part[-1]) + 1) for part in np.split(positions, cuts)]


def _split_tall_rows(rows, projection, typical_height):
    """Split merged lines only when each proposed boundary has a local valley."""
    if typical_height <= 0:
        return list(rows)
    expanded = []
    for top, bottom in rows:
        height = bottom - top
        parts = round(height / typical_height) if typical_height else 1
        if parts < 2 or height <= typical_height * 1.55:
            expanded.append((top, bottom))
            continue
        cuts = [top]
        for part in range(1, parts):
            expected = top + height * part / parts
            radius = typical_height * .2
            low = max(cuts[-1] + round(typical_height * .4), round(expected - radius))
            high = min(bottom - round(typical_height * .4), round(expected + radius))
            if low > high:
                break
            window = projection[low:high + 1]
            minima = low + np.flatnonzero(window == window.min())
            cut = int(minima[np.argmin(np.abs(minima - expected))])
            shoulder = max(1, round(typical_height * .45))
            before = projection[max(top, cut - shoulder):cut]
            after = projection[cut + 1:min(bottom, cut + shoulder + 1)]
            if not len(before) or not len(after):
                break
            strength = min(np.percentile(before, 75), np.percentile(after, 75))
            if strength <= 0 or projection[cut] >= strength * .85:
                break
            cuts.append(cut)
        if len(cuts) != parts:
            expanded.append((top, bottom))
            continue
        expanded.extend(zip(cuts, [*cuts[1:], bottom]))
    return expanded


def bands(mask, axis):
    projection = np.count_nonzero(mask, axis=axis)
    spans = runs(projection > 0)
    if not spans:
        return []
    typical = float(np.percentile([b - a for a, b in spans], 75))
    return runs(projection > 0, max(2, round(typical * .18)))


def _embossed_candidates(array):
    """Find similarly sized low-contrast glyph blocks in an object photo."""
    height, width = array.shape
    short = min(height, width)
    block = max(15, round(short / 32) * 2 + 1)
    masks = []
    for source in (array, 255 - array):
        masks.append(cv2.adaptiveThreshold(source, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                           cv2.THRESH_BINARY_INV, block, 5))
    best, best_score = [], 0
    min_side = max(10, round(short * .07))
    max_side = max(min_side + 1, round(short * .45))
    for mask in masks:
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        raw = []
        for label in range(1, count):
            x, y, item_width, item_height, area = stats[label]
            ratio = item_width / max(1, item_height)
            if (min_side <= item_width <= max_side and min_side <= item_height <= max_side
                    and .55 <= ratio <= 1.8 and area >= min_side * min_side * .12
                    and x > 2 and y > 2 and x + item_width < width - 2 and y + item_height < height - 2):
                raw.append((int(x), int(y), int(item_width), int(item_height), int(area)))
        if len(raw) < 2:
            continue
        strongest = max(item[4] for item in raw)
        raw = [item for item in raw if item[4] >= strongest * .5]
        if len(raw) < 2:
            continue
        median_width = float(np.median([item[2] for item in raw]))
        median_height = float(np.median([item[3] for item in raw]))
        median_area = float(np.median([item[4] for item in raw]))
        selected = [item for item in raw
                    if .62 <= item[2] / median_width <= 1.55
                    and .62 <= item[3] / median_height <= 1.55
                    and .38 <= item[4] / median_area <= 2.2]
        # A detached rim/handle can have glyph-like dimensions. Require a
        # similarly sized neighbour, as an inscription forms a local group.
        centers = [(x + w / 2, y + h / 2) for x, y, w, h, _ in selected]
        neighbour_distance = max(median_width, median_height) * 2.25
        selected = [item for index, item in enumerate(selected)
                    if any(0 < np.hypot(cx - centers[index][0], cy - centers[index][1])
                           <= neighbour_distance
                           for other, (cx, cy) in enumerate(centers) if other != index)]
        score = sum(item[4] for item in selected)
        if len(selected) >= 2 and score > best_score:
            best, best_score = selected, score
    return best


def _embossed_boxes(array, image, direction):
    return _ordered_candidate_boxes(_embossed_candidates(array), array.shape, image, direction)


def _ordered_candidate_boxes(candidates, shape, image, direction):
    if len(candidates) < 2:
        return []
    height, width = shape
    vertical = direction == "vertical"
    working = [(y, x, item_height, item_width, area) if vertical else (x, y, item_width, item_height, area)
               for x, y, item_width, item_height, area in candidates]
    centers = [(x + item_width / 2, y + item_height / 2)
               for x, y, item_width, item_height, _ in working]
    typical_height = float(np.median([item[3] for item in working]))
    rows = []
    for index in sorted(range(len(working)), key=lambda i: centers[i][1]):
        row = next((row for row in rows
                    if abs(centers[index][1] - np.mean([centers[i][1] for i in row]))
                    <= typical_height * .72), None)
        if row is None:
            rows.append([index])
        else:
            row.append(index)
    ordered = []
    for row_index, row in enumerate(sorted(rows, key=lambda row: np.mean([centers[i][1] for i in row]), reverse=vertical)):
        for index in sorted(row, key=lambda i: centers[i][0]):
            x, y, item_width, item_height, _ = working[index]
            if vertical:
                x, y, item_width, item_height = y, x, item_height, item_width
            ordered.append((x, y, item_width, item_height, row_index))
    sx, sy = image.width / width, image.height / height
    boxes = []
    for x, y, item_width, item_height, line_index in ordered:
        x1, y1 = x * sx, y * sy
        x2, y2 = (x + item_width) * sx, (y + item_height) * sy
        boxes.append({"bbox_xyxy": [max(0, int(x1) - 2), max(0, int(y1) - 2),
                                     min(image.width, int(np.ceil(x2)) + 2),
                                     min(image.height, int(np.ceil(y2)) + 2)],
                      "line_index": line_index})
    return boxes


def _incised_text(array):
    """Extract bright incisions on a contrasting stone surface, conservatively."""
    short = min(array.shape)
    smooth = cv2.GaussianBlur(array, (0, 0), max(.6, short * .0014))
    background = cv2.GaussianBlur(array, (0, 0), max(3, short * .018))
    _, surface = cv2.threshold(background, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    candidates = []
    for inverted in (False, True):
        contours, _ = cv2.findContours(255 - surface if inverted else surface,
                                       cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            fraction = cv2.contourArea(contour) / array.size
            if .25 < fraction < .96:
                candidates.append((fraction, inverted, contour))
    if not candidates:
        return None
    _, inverted, contour = max(candidates, key=lambda item: item[0])
    if inverted:
        smooth = 255 - smooth
    surface[:] = 0
    cv2.drawContours(surface, [contour], -1, 255, -1)
    kernel = max(3, round(short * .015) | 1)
    surface = cv2.erode(surface, np.ones((kernel, kernel), np.uint8))
    residual = smooth.astype(np.float32) - cv2.GaussianBlur(smooth, (0, 0), max(2, short * .0071))
    mask = ((residual > 18) & (surface > 0)).astype(np.uint8) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, np.uint8)
    keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= max(20, short * short * .00021)) * 255
    mask = keep[labels]
    projection = cv2.GaussianBlur(np.count_nonzero(mask, axis=1).astype(float)[:, None],
                                  (1, 0), max(2, short * .006)).ravel()
    rows = runs(projection > max(3, np.percentile(projection, 90) * .23), round(short * .0095))
    rows = [(a, b) for a, b in rows if b - a > short * .06]
    if len(rows) < 3:
        return None
    typical = float(np.median([b - a for a, b in rows]))
    if not short * .06 < typical < short * .3:
        return None
    rows = _split_tall_rows(rows, projection, typical)
    typical = float(np.median([b - a for a, b in rows]))
    boxes = []
    for line_index, (top, bottom) in enumerate(rows):
        line = mask[top:bottom]
        projection = cv2.GaussianBlur(np.count_nonzero(line, axis=0).astype(float)[:, None],
                                      (1, 0), max(1, short * .0036)).ravel()
        spans = runs(projection > max(2, np.percentile(projection, 90) * .08), round(typical * .10))
        for left, right in spans:
            if right - left < typical * .4:
                continue
            cells = max(1, round((right - left) / typical)) if right - left > typical * 1.65 else 1
            cuts = [left]
            for cell in range(1, cells):
                expected = left + (right - left) * cell / cells
                lo = max(cuts[-1] + 2, round(expected - typical * .18))
                hi = min(right - 2, round(expected + typical * .18))
                if lo > hi:
                    break
                cuts.append(lo + int(np.argmin(projection[lo:hi + 1])))
            cuts.append(right)
            for a, b in zip(cuts, cuts[1:]):
                ys, xs = np.nonzero(line[:, a:b])
                if len(xs) < typical * typical * .025:
                    continue
                x1, x2 = a + int(xs.min()), a + int(xs.max()) + 1
                y1, y2 = top + int(ys.min()), top + int(ys.max()) + 1
                if y2 - y1 < typical * .4:
                    continue
                boxes.append({"bbox_xyxy": [x1, y1, x2, y2], "line_index": line_index})
    if len(boxes) < 9 or len({box["line_index"] for box in boxes}) < 3:
        return None
    return mask, boxes


def _shallow_incised_text(array):
    """Use a common working scale and polarity before finding shallow grooves."""
    if min(array.shape) < 160:
        return None
    original_shape = array.shape
    edge = max(1, min(array.shape) // 20)
    border = np.concatenate((array[:edge].ravel(), array[-edge:].ravel(),
                             array[:, :edge].ravel(), array[:, -edge:].ravel()))
    # Canonicalize before interpolation to avoid opposite rounding of light
    # and dark pixels creating different line detections after inversion.
    if np.median(border) < np.median(array):
        array = 255 - array
    result = None
    # Resampling can erase or split weak groove edges. Keep the existing
    # linear passes first; only failed small inputs receive sharper upsampling.
    # A corroborated layout is still required, without a target glyph count.
    attempts = [(800, cv2.INTER_LINEAR), (600, cv2.INTER_LINEAR)]
    if min(array.shape) < 600:
        attempts.extend([(800, cv2.INTER_CUBIC), (600, cv2.INTER_CUBIC)])
    for short_edge, interpolation in attempts:
        scale = min(short_edge / min(array.shape), DETECTION_EDGE / max(array.shape))
        size = (round(array.shape[1] * scale), round(array.shape[0] * scale))
        working = cv2.resize(array, size, interpolation=interpolation)
        result = _shallow_incised_working(working)
        if result is not None:
            break
    if result is None:
        return None
    mask, regions = result
    sx, sy = original_shape[1] / working.shape[1], original_shape[0] / working.shape[0]
    for region in regions:
        a, b, c, d = region["bbox_xyxy"]
        region["bbox_xyxy"] = [int(np.floor(a * sx)), int(np.floor(b * sy)),
                               min(original_shape[1], int(np.ceil(c * sx))),
                               min(original_shape[0], int(np.ceil(d * sy)))]
    return cv2.resize(mask, (original_shape[1], original_shape[0]), interpolation=cv2.INTER_NEAREST), regions


def _shallow_incised_working(array):
    """Find groups of straight shallow grooves inside a contrasting object.

    This fallback uses image geometry only. It does not assume a glyph count,
    transcription or object identity, and declines isolated scratches and rims.
    """
    short = min(array.shape)
    if short < 160:
        return None
    smooth = cv2.GaussianBlur(array, (0, 0), max(.8, short * .0016))
    background = cv2.GaussianBlur(smooth, (0, 0), short * .02)
    _, surface = cv2.threshold(background, 0, 255, cv2.THRESH_OTSU + cv2.THRESH_BINARY_INV)
    surfaces = []
    for candidate in (surface, 255 - surface):
        contours, _ = cv2.findContours(candidate, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        surfaces.extend(c for c in contours if .15 < cv2.contourArea(c) / array.size < .9)
    if not surfaces:
        return None
    surface = np.zeros_like(array)
    cv2.drawContours(surface, [max(surfaces, key=cv2.contourArea)], -1, 255, -1)
    kernel = max(3, round(short * .08) | 1)
    surface = cv2.erode(surface, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel, kernel)))
    # Suppress the broad lighting transitions at a rim, handle or hole.
    gx = cv2.Sobel(background, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(background, cv2.CV_32F, 0, 1, ksize=3) / 8
    surface[np.hypot(gx, gy) > 1.] = 0
    lines = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(smooth)[0]
    if lines is None:
        return None
    strokes = np.zeros_like(array)
    segments = []
    for x1, y1, x2, y2 in lines[:, 0]:
        length = float(np.hypot(x2 - x1, y2 - y1))
        if not short * .025 <= length <= short * .27:
            continue
        points = np.linspace((x1, y1), (x2, y2), 15).round().astype(int)
        points[:, 0] = np.clip(points[:, 0], 0, array.shape[1] - 1)
        points[:, 1] = np.clip(points[:, 1], 0, array.shape[0] - 1)
        if (surface[points[:, 1], points[:, 0]] > 0).mean() < .9:
            continue
        cv2.line(strokes, (round(x1), round(y1)), (round(x2), round(y2)), 255,
                 max(1, round(short * .0027)))
        segments.append(((x1 + x2) / 2, (y1 + y2) / 2))
    if not segments:
        return None
    projection = cv2.GaussianBlur(np.count_nonzero(strokes, axis=1).astype(float)[:, None],
                                  (1, 0), short * .012).ravel()
    rows = runs(projection > max(2, projection.max() * .08), round(short * .025))
    rows = [(a, b) for a, b in rows if short * .10 < b - a < short * .45]
    regions = []
    pad = max(3, round(short * .02))
    for line_index, (top, bottom) in enumerate(rows):
        projection = cv2.GaussianBlur(np.count_nonzero(strokes[top:bottom], axis=0).astype(float)[:, None],
                                      (1, 0), short * .012).ravel()
        spans = runs(projection > max(1, projection.max() * .04), round(short * .025))
        for left, right in spans:
            if not .5 <= (right - left) / (bottom - top) <= 1.8:
                continue
            count = sum(left <= x < right and top <= y < bottom for x, y in segments)
            if count < 3:
                continue
            regions.append({"bbox_xyxy": [max(0, left - pad), max(0, top - pad),
                                          min(array.shape[1], right + pad), min(array.shape[0], bottom + pad)],
                            "line_index": line_index})
    # A handle can contain several straight highlights in one small block.
    # Require corroborating blocks on each retained row rather than counting
    # every isolated cluster as text.
    populated = {i for i in range(len(rows)) if sum(r["line_index"] == i for r in regions) >= 2}
    regions = [r for r in regions if r["line_index"] in populated]
    if len(populated) < 2:
        return None
    # Local high-pass contrast retains groove highlights while removing the
    # object's overall colour. Only coherent components near detected strokes
    # survive; the untouched input remains the coordinate/evidence reference.
    residual = smooth.astype(np.float32) - cv2.GaussianBlur(smooth, (0, 0), max(2, short * .008))
    support = cv2.dilate(strokes, np.ones((max(3, round(short * .025) | 1),) * 2, np.uint8))
    mask = ((np.abs(residual) > 4) & (surface > 0) & (support > 0)).astype(np.uint8) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, np.uint8)
    for index, (_, _, w, h, area) in enumerate(stats[1:], 1):
        if max(w, h) >= short * .02 and area >= short * short * .000025:
            keep[index] = 255
    mask = keep[labels]
    allowed = np.zeros_like(mask)
    for region in regions:
        left, top, right, bottom = region["bbox_xyxy"]
        allowed[top:bottom, left:right] = 255
    return cv2.bitwise_and(mask, allowed), regions


def _dense_rubbing_text(array):
    """Separate repeated light glyphs within several dark rubbing fragments.

    A bright page border cannot determine the stroke polarity of a rubbing.
    Work inside filled fragment contours instead, remove isolated grain, and
    require corroborating line spacing before proposing individual regions.
    No character prediction or expected character count is used here.
    """
    if min(array.shape) < 160:
        return None
    original_shape = array.shape
    edge = max(1, min(array.shape) // 30)
    border = np.concatenate((array[:edge].ravel(), array[-edge:].ravel(),
                             array[:, :edge].ravel(), array[:, -edge:].ravel()))
    if np.median(border) < np.median(array):
        array = 255 - array
    scale = min(600 / min(array.shape), DETECTION_EDGE / max(array.shape))
    working = cv2.resize(array, (round(array.shape[1] * scale), round(array.shape[0] * scale)),
                         interpolation=cv2.INTER_LINEAR)
    short = min(working.shape)
    smooth = cv2.medianBlur(working, 3)
    background = cv2.GaussianBlur(smooth, (0, 0), short * .01)
    threshold, dark = cv2.threshold(background, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    surface = np.zeros_like(working)
    for contour in contours:
        if .012 < cv2.contourArea(contour) / working.size < .96:
            cv2.drawContours(surface, [contour], -1, 255, -1)
    surface = cv2.erode(surface, np.ones((3, 3), np.uint8))
    if not .08 < np.mean(surface > 0) < .92:
        return None
    mask = ((smooth > threshold) & (surface > 0)).astype(np.uint8) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, np.uint8)
    keep[1:] = ((stats[1:, cv2.CC_STAT_AREA] >= 7)
                & (np.max(stats[1:, 2:4], axis=1) >= 4)) * 255
    mask = keep[labels]
    regions = _rubbing_regions(mask)
    if regions is None:
        return None
    return _rubbing_coordinates(mask, regions, original_shape)


def _rubbing_regions(mask, max_pitch=.18, min_regions=12, min_lines=3, estimate_columns=False):
    short = min(mask.shape)
    if not .015 < np.mean(mask > 0) < .35:
        return None
    projection = cv2.GaussianBlur(np.count_nonzero(mask, axis=1).astype(float)[:, None],
                                  (1, 0), max(1, short * .003)).ravel()
    detrended = projection - cv2.GaussianBlur(projection[:, None], (1, 0), short * .09).ravel()
    correlation = np.correlate(detrended, detrended, "full")[len(projection) - 1:]
    low, high = max(2, round(short * .04)), min(len(correlation) - 1, round(short * max_pitch))
    peaks = [i for i in range(low, high)
             if correlation[i] >= correlation[i - 1] and correlation[i] > correlation[i + 1]]
    if not peaks or correlation[0] <= 0:
        return None
    pitch = max(peaks, key=lambda i: correlation[i])
    if correlation[pitch] / correlation[0] < .16:
        return None
    x_pitch = pitch
    if estimate_columns:
        xp = cv2.GaussianBlur(np.count_nonzero(mask, axis=0).astype(float)[:, None],
                              (1, 0), max(1, short * .003)).ravel()
        xd = xp - cv2.GaussianBlur(xp[:, None], (1, 0), short * .09).ravel()
        xc = np.correlate(xd, xd, 'full')[len(xp) - 1:]
        options = [i for i in range(max(2, round(pitch * .55)), min(len(xc) - 1, round(pitch * 1.3)))
                   if xc[i] >= xc[i - 1] and xc[i] > xc[i + 1]]
        if options and xc[0] > 0:
            candidate = max(options, key=lambda i: xc[i])
            if xc[candidate] / xc[0] >= .18:
                x_pitch = candidate
    radius = max(3, round(pitch * .38))
    cuts = []
    for y in range(radius, len(projection) - radius):
        if projection[y] > projection[y - radius:y + radius + 1].min():
            continue
        before = np.percentile(projection[y - radius:y], 90)
        after = np.percentile(projection[y + 1:y + radius + 1], 90)
        if projection[y] < min(before, after) * .72 and min(before, after) > 4:
            if cuts and y - cuts[-1] < pitch * .45:
                if projection[y] < projection[cuts[-1]]:
                    cuts[-1] = y
            else:
                cuts.append(y)
    rows = []
    for start, end in zip([0, *cuts], [*cuts, len(projection)]):
        occupied = np.flatnonzero(projection[start:end] > max(2, projection[start:end].max() * .12))
        if len(occupied):
            top, bottom = start + int(occupied[0]), start + int(occupied[-1]) + 1
            if pitch * .3 <= bottom - top <= pitch * 1.5:
                rows.append((top, bottom))
    regions = []
    for line_index, (top, bottom) in enumerate(rows):
        line = mask[top:bottom]
        xp = cv2.GaussianBlur(np.count_nonzero(line, axis=0).astype(float)[:, None],
                              (1, 0), max(1, pitch * .025)).ravel()
        if not np.any(xp > 0):
            continue
        spans = runs(xp > max(1, np.percentile(xp[xp > 0], 75) * .12), round(pitch * .09))
        for left, right in spans:
            if right - left < pitch * .23:
                continue
            cells = max(1, round((right - left) / x_pitch)) if right - left > x_pitch * 1.4 else 1
            xcuts = [left]
            for cell in range(1, cells):
                expected = left + (right - left) * cell / cells
                lo = max(xcuts[-1] + 2, round(expected - pitch * .22))
                hi = min(right - 2, round(expected + pitch * .22))
                if lo <= hi:
                    xcuts.append(lo + int(np.argmin(xp[lo:hi + 1])))
            for a, b in zip(xcuts, [*xcuts[1:], right]):
                ys, xs = np.nonzero(line[:, a:b])
                if len(xs) < pitch * pitch * .025:
                    continue
                x1, x2 = a + int(xs.min()), a + int(xs.max()) + 1
                y1, y2 = top + int(ys.min()), top + int(ys.max()) + 1
                if min(x2 - x1, y2 - y1) < pitch * .28:
                    continue
                regions.append({"bbox_xyxy": [x1, y1, x2, y2], "line_index": line_index})
    populated = {r["line_index"] for r in regions
                 if sum(b["line_index"] == r["line_index"] for b in regions) >= 3}
    if len(regions) < min_regions or len(populated) < min_lines:
        return None
    return regions


def _rubbing_coordinates(mask, regions, original_shape):
    sx, sy = original_shape[1] / mask.shape[1], original_shape[0] / mask.shape[0]
    for region in regions:
        a, b, c, d = region["bbox_xyxy"]
        region["bbox_xyxy"] = [max(0, int(np.floor(a * sx)) - 1), max(0, int(np.floor(b * sy)) - 1),
                               min(original_shape[1], int(np.ceil(c * sx)) + 1),
                               min(original_shape[0], int(np.ceil(d * sy)) + 1)]
    return cv2.resize(mask, (original_shape[1], original_shape[0]), interpolation=cv2.INTER_NEAREST), regions


def _stone_rubbing_text(rgb):
    """Use neutral stone surfaces to exclude cloth, pale rims and thin cracks.

    Several corroborating rows are required. These remain segmentation proposals,
    never character labels or a prescribed count for an individual photograph.
    """
    if min(rgb.shape[:2]) < 160:
        return None
    original_shape = rgb.shape[:2]
    scale = min(600 / min(original_shape), DETECTION_EDGE / max(original_shape))
    working = cv2.resize(rgb, (round(rgb.shape[1] * scale), round(rgb.shape[0] * scale)),
                         interpolation=cv2.INTER_LINEAR)
    short = min(working.shape[:2])
    neutral = cv2.cvtColor(working, cv2.COLOR_RGB2HSV)[:, :, 1] < 90
    if np.mean(neutral) < .15:
        return None
    smooth = cv2.medianBlur(cv2.cvtColor(working, cv2.COLOR_RGB2GRAY), 3)
    background = cv2.GaussianBlur(smooth, (0, 0), short * .01)
    values = background[neutral]
    if np.percentile(values, 90) - np.percentile(values, 10) < 25:
        return None
    threshold, _ = cv2.threshold(values, 0, 255, cv2.THRESH_OTSU)
    dark = ((background < threshold) & neutral).astype(np.uint8) * 255
    colored_background = np.mean(~neutral) > .15
    if not colored_background:
        # Break slender shadow/crack bridges before selecting the text-bearing slab.
        kernel = max(3, round(short * .03) | 1)
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((kernel, kernel), np.uint8))
    contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = [c for c in contours if .03 < cv2.contourArea(c) / dark.size < .9]
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    surface = np.zeros_like(dark)
    # On a colored cloth, a bounded neutral slab can include its carved edge;
    # a gray photograph needs the actual contour to avoid filling pale blank stone.
    cv2.drawContours(surface, [cv2.convexHull(contour) if colored_background else contour], -1, 255, -1)
    surface = cv2.erode(surface, np.ones((5, 5), np.uint8))
    mask = ((smooth > threshold) & (surface > 0)).astype(np.uint8) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, np.uint8)
    keep[1:] = ((stats[1:, cv2.CC_STAT_AREA] >= 7)
                & (np.max(stats[1:, 2:4], axis=1) >= 4)) * 255
    mask = keep[labels]
    regions = _rubbing_regions(mask, max_pitch=.28, min_regions=9, min_lines=3, estimate_columns=True)
    if regions is None:
        return None
    return _rubbing_coordinates(mask, regions, original_shape)


def _projection_page(image, direction="auto", polarity="auto"):
    if not isinstance(direction, str) or direction not in {"auto", "horizontal", "vertical"}:
        raise ValueError("direction must be auto, horizontal or vertical.")
    if not isinstance(polarity, str) or polarity not in {"auto", "dark_on_light", "light_on_dark"}:
        raise ValueError("polarity must be auto, dark_on_light or light_on_dark.")
    gray = ImageOps.grayscale(image)
    if min(gray.size) < 4:
        raise ValueError("Image must be at least 4 pixels in each dimension.")
    scale = min(1, DETECTION_EDGE / max(gray.size))
    size = tuple(max(1, round(value * scale)) for value in gray.size)
    array = np.asarray(gray.resize(size, Image.Resampling.LANCZOS))
    original_array = array
    threshold, _ = cv2.threshold(array, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    edge = max(1, min(size) // 40)
    border = np.concatenate((array[:edge].ravel(), array[-edge:].ravel(),
                             array[:, :edge].ravel(), array[:, -edge:].ravel()))
    resolved = polarity
    if polarity == "auto":
        resolved = "light_on_dark" if float(np.median(border)) <= threshold else "dark_on_light"
    inverted = resolved == "light_on_dark"
    prepared = ImageOps.invert(gray) if inverted else gray
    metadata = {"requested": polarity, "resolved": resolved, "inverted": inverted,
                "automatic_detection_is_heuristic": polarity == "auto"}
    warnings = []
    if int(array.max()) - int(array.min()) < 8:
        return prepared, [], {"direction": direction if direction != "auto" else "horizontal",
                              "input_polarity": metadata, "warnings": ["no_text_detected"]}
    if inverted:
        array = 255 - array
    # Flatten slow illumination changes before Otsu thresholding.
    background = cv2.GaussianBlur(array, (0, 0), max(7, min(size) / 25))
    flattened = cv2.divide(array, np.maximum(background, 1), scale=255)
    _, mask = cv2.threshold(flattened, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    keep = np.zeros(count, dtype=np.uint8)
    for label in range(1, count):
        _, _, width, height, area = stats[label]
        # Tiny detached strokes are common in Tangut glyphs; retain them so
        # they can join their character through the projection-based grouping.
        if area >= max(2, mask.size // 8_000_000) and max(width, height) >= 2:
            if max(width, height) > 25 * max(1, min(width, height)):
                continue
            keep[label] = 255
    mask = keep[labels]
    if not mask.any() or np.count_nonzero(mask) / mask.size > .65:
        return prepared, [], {"direction": direction if direction != "auto" else "horizontal",
                              "input_polarity": metadata, "warnings": ["no_text_detected"]}
    rows, columns = bands(mask, 1), bands(mask, 0)
    if direction == "auto":
        def spacing(spans):
            if len(spans) < 2:
                return 0
            return float(np.median([spans[i][0] - spans[i - 1][1] for i in range(1, len(spans))])) / max(1, np.median([b - a for a, b in spans]))
        row_spacing, column_spacing = spacing(rows), spacing(columns)
        direction = "vertical" if len(rows) > 1 and (len(columns) == 1 or column_spacing > row_spacing * 1.15) else "horizontal"
        warnings.append("reading_direction_inferred")
    horizontal = direction == "horizontal"
    oriented = mask if horizontal else mask.T
    lines = rows if horizontal else list(reversed(columns))
    boxes = []
    for line_index, (top, bottom) in enumerate(lines):
        line = oriented[top:bottom]
        height = bottom - top
        projection = np.count_nonzero(line, axis=0)
        spans = runs(projection > 0, max(2, round(height * .12)))
        merged = []
        for left, right in spans:
            if (merged and (merged[-1][1] - merged[-1][0] < height * .55 or right - left < height * .38)
                    and right - merged[-1][0] <= height * 1.15
                    and left - merged[-1][1] < height * .4):
                merged[-1] = (merged[-1][0], right)
            else:
                merged.append((left, right))
        for left, right in merged:
            # Touching square glyphs: cut near expected cell boundaries at ink minima.
            cells = max(1, round((right - left) / height)) if right - left > height * 1.65 else 1
            cuts = [left]
            for cell in range(1, cells):
                expected = left + (right - left) * cell / cells
                lo = max(cuts[-1] + 2, round(expected - height * .18))
                hi = min(right - 2, round(expected + height * .18))
                if lo > hi:
                    break
                cuts.append(lo + int(np.argmin(projection[lo:hi + 1])))
            cuts.append(right)
            if cells > 1 and "touching_glyphs_split_heuristically" not in warnings:
                warnings.append("touching_glyphs_split_heuristically")
            for a, b in zip(cuts, cuts[1:]):
                ys, xs = np.nonzero(line[:, a:b])
                if len(xs) < 6:
                    continue
                x1, x2 = a + int(xs.min()), a + int(xs.max()) + 1
                y1, y2 = top + int(ys.min()), top + int(ys.max()) + 1
                if min(x2 - x1, y2 - y1) < 3:
                    continue
                coords = (x1, y1, x2, y2) if horizontal else (y1, x1, y2, x2)
                # Original-image coordinates, with a small background margin for normalization.
                sx, sy = image.width / size[0], image.height / size[1]
                x1, y1, x2, y2 = coords
                box = [max(0, int(np.floor(x1 * sx)) - 2), max(0, int(np.floor(y1 * sy)) - 2),
                       min(image.width, int(np.ceil(x2 * sx)) + 2), min(image.height, int(np.ceil(y2 * sy)) + 2)]
                boxes.append({"bbox_xyxy": box, "line_index": line_index})
    if boxes:
        typical = np.median([max(r["bbox_xyxy"][2] - r["bbox_xyxy"][0],
                                  r["bbox_xyxy"][3] - r["bbox_xyxy"][1]) for r in boxes])
        boxes = [r for r in boxes if max(r["bbox_xyxy"][2] - r["bbox_xyxy"][0],
                                         r["bbox_xyxy"][3] - r["bbox_xyxy"][1]) >= typical * .16]
    if not boxes:
        warnings.append("no_text_detected")
    return prepared, boxes, {"direction": direction, "input_polarity": metadata, "warnings": warnings}


def _layout_quality(boxes, size):
    """Geometric plausibility only; neither a text count nor OCR confidence."""
    if not boxes:
        return 0.
    short = min(size)
    scores = []
    for box in boxes:
        x1, y1, x2, y2 = box["bbox_xyxy"]
        width, height = x2 - x1, y2 - y1
        if min(width, height) <= 0:
            return 0.
        aspect = min(width, height) / max(width, height)
        # Whole objects and background strips should not beat individual glyphs.
        oversized = min(width, height) > short * .55
        scores.append(aspect * (.1 if oversized else 1.))
    return float(np.mean(scores))


def segment_page(image, direction="auto", polarity="auto"):
    prepared, boxes, metadata = _projection_page(image, direction, polarity)
    gray = ImageOps.grayscale(image)
    scale = min(1, DETECTION_EDGE / max(gray.size))
    size = tuple(max(1, round(value * scale)) for value in gray.size)
    array = np.asarray(gray.resize(size, Image.Resampling.LANCZOS))
    profile = "projection_text" if boxes else "no_text"
    quality = _layout_quality(boxes, image.size)
    projection_quality = quality
    # A large object silhouette remains a poor text proposal even when tiny
    # square specks raise the unweighted mean aspect score of the layout.
    oversized_projection = any(min(r["bbox_xyxy"][2] - r["bbox_xyxy"][0],
                                   r["bbox_xyxy"][3] - r["bbox_xyxy"][1]) > min(image.size) * .55
                               for r in boxes)
    # Blank images cannot benefit from local contrast enhancement.
    if int(array.max()) - int(array.min()) >= 8:
        if quality < .65:
            embossed = _embossed_boxes(array, image, metadata["direction"])
            embossed_quality = _layout_quality(embossed, image.size)
            if embossed and embossed_quality > quality + .08:
                boxes, quality, profile = embossed, embossed_quality, "relief_text"
        incised = _incised_text(array)
        if incised is not None:
            mask, regions = incised
            candidates = [(x1, y1, x2 - x1, y2 - y1, 1)
                          for box in regions for x1, y1, x2, y2 in [box["bbox_xyxy"]]]
            incised_boxes = _ordered_candidate_boxes(candidates, array.shape, image, metadata["direction"])
            incised_quality = _layout_quality(incised_boxes, image.size)
            # Apply the fallback margin against projection, so evaluating relief
            # first cannot prevent a better incision layout from winning.
            # Extra regions alone are not evidence: elongated fragments must
            # not replace an otherwise plausible relief layout.
            more_complete_layout = (len(incised_boxes) >= max(9, round(len(boxes) * 1.5))
                                    and incised_quality >= max(.7, quality - .12))
            if (incised_quality > projection_quality + .08
                    and (incised_quality > quality or more_complete_layout)):
                boxes, quality, profile = incised_boxes, incised_quality, "incised_text"
                prepared = Image.fromarray(255 - mask).resize(image.size, Image.Resampling.LANCZOS)
        if projection_quality < .65 or oversized_projection:
            shallow = _shallow_incised_text(array)
            if shallow is not None:
                mask, regions = shallow
                candidates = [(a, b, c - a, d - b, 1)
                              for r in regions for a, b, c, d in [r["bbox_xyxy"]]]
                shallow_boxes = _ordered_candidate_boxes(candidates, array.shape, image, metadata["direction"])
                shallow_quality = _layout_quality(shallow_boxes, image.size)
                if shallow_quality >= .65 and shallow_quality > quality + .08:
                    boxes, quality, profile = shallow_boxes, shallow_quality, "shallow_incised_text"
                    prepared = Image.fromarray(255 - mask).resize(image.size, Image.Resampling.LANCZOS)
        # Dense rubbings can otherwise score well as a few square stone pieces.
        # Require repeated small regions and materially broader coverage before
        # replacing a plausible existing layout; count alone is insufficient.
        rubbing = _dense_rubbing_text(array)
        if rubbing is None:
            rgb = np.asarray(image.convert('RGB').resize(size, Image.Resampling.LANCZOS))
            rubbing = _stone_rubbing_text(rgb)
        if rubbing is not None:
            mask, regions = rubbing
            sx, sy = image.width / array.shape[1], image.height / array.shape[0]
            rubbing_boxes = [{"bbox_xyxy": [int(np.floor(a * sx)), int(np.floor(b * sy)),
                                            min(image.width, int(np.ceil(c * sx))),
                                            min(image.height, int(np.ceil(d * sy)))],
                               "line_index": r["line_index"]}
                              for r in regions for a, b, c, d in [r["bbox_xyxy"]]]
            rubbing_quality = _layout_quality(rubbing_boxes, image.size)
            if (len(rubbing_boxes) >= max(12, len(boxes) * 1.2)
                    and rubbing_quality >= max(.60, quality - .18)):
                if metadata["direction"] == "vertical":
                    candidates = [(a, b, c - a, d - b, 1)
                                  for r in rubbing_boxes for a, b, c, d in [r["bbox_xyxy"]]]
                    rubbing_boxes = _ordered_candidate_boxes(candidates, (image.height, image.width), image, "vertical")
                boxes, quality, profile = rubbing_boxes, rubbing_quality, "dense_rubbing_text"
                prepared = Image.fromarray(255 - mask).resize(image.size, Image.Resampling.LANCZOS)
    warnings = metadata["warnings"]
    if profile != "projection_text":
        warnings[:] = [w for w in warnings if w not in {"no_text_detected", "touching_glyphs_split_heuristically"}]
    if profile == "relief_text":
        warnings.append("low_contrast_object_text_segmentation")
    elif profile == "incised_text":
        warnings.append("bright_incisions_segmented_heuristically")
    elif profile == "shallow_incised_text":
        warnings.append("shallow_incisions_segmented_heuristically")
    elif profile == "dense_rubbing_text":
        warnings.append("dense_rubbing_segmented_heuristically")
    if boxes and any(box["bbox_xyxy"][0] <= 2 or box["bbox_xyxy"][1] <= 2
                     or box["bbox_xyxy"][2] >= image.width - 2
                     or box["bbox_xyxy"][3] >= image.height - 2 for box in boxes):
        warnings.append("some_glyphs_touch_image_edge")
    if not boxes:
        warnings[:] = ["no_text_detected"]
    metadata["image_profile"] = profile
    metadata["segmentation_quality"] = quality
    metadata["profile_selection_is_heuristic"] = True
    return prepared, boxes, metadata
