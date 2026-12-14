"""Validate user-edited boxes before classifying them against the full input."""

MAX_EDITED_BOXES = 64


def validate_boxes(payload, size):
    if payload.get('bbox_xyxy') is not None:
        raise ValueError('Use the complete recognition input image with boxes.')
    boxes = payload.get('boxes')
    if not isinstance(boxes, list) or not 1 <= len(boxes) <= MAX_EDITED_BOXES:
        raise ValueError(f'Provide 1 to {MAX_EDITED_BOXES} boxes per request.')
    width, height = size
    seen = set()
    for box in boxes:
        if (not isinstance(box, list) or len(box) != 4
                or any(type(value) is not int for value in box)
                or not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)
                or box[2] - box[0] < 4 or box[3] - box[1] < 4):
            raise ValueError('Each box must contain four integers, be inside the image and at least 4 pixels wide and high.')
        if tuple(box) in seen:
            raise ValueError('Duplicate boxes are not allowed.')
        seen.add(tuple(box))
    return boxes
