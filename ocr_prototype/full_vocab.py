"""GPU fine-tuning for every character in the current local dictionary and words."""

import argparse
import hashlib
import json
import math
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import pipeline as p

ROOT = p.ARTIFACTS / "full_vocab_v1"
LATEST_ROOT = p.ARTIFACTS / "full_vocab_latest_20261020_v2"
FONT = p.ARTIFACTS / "font/NotoSerifTangut-Regular.ttf"
SOURCE = p.ARTIFACTS / "runs/gpu_photo_fit_v3/model.pt"
SIZE = 96
LIMITATION = "Single-font synthetic development only; no independent real-photo accuracy, unknown-class rejection, or full-page translation verified."


def input_polarity(image, polarity="auto"):
    if not isinstance(polarity, str) or polarity not in {"auto", "dark_on_light", "light_on_dark"}:
        raise ValueError("polarity must be auto, dark_on_light or light_on_dark.")
    gray = ImageOps.grayscale(ImageOps.exif_transpose(image))
    if min(gray.size) < 4 or gray.width * gray.height > 12_000_000:
        raise ValueError("Supply a cropped glyph image between 4 pixels and 12 million pixels.")
    resolved = polarity
    if polarity == "auto":
        array = np.asarray(gray)
        low, high = np.percentile(array, [5, 95])
        # Estimate the background at the crop edges, not from model confidence.
        edge = max(1, min(gray.size) // 20)
        border = np.concatenate((array[:edge].ravel(), array[-edge:].ravel(),
                                 array[:, :edge].ravel(), array[:, -edge:].ravel()))
        resolved = "light_on_dark" if high - low >= 1 and np.median(border) < (low + high) / 2 else "dark_on_light"
    inverted = resolved == "light_on_dark"
    return ImageOps.invert(gray) if inverted else gray, {
        "requested": polarity, "resolved": resolved, "inverted": inverted,
        "automatic_detection_is_heuristic": polarity == "auto",
    }


def normalized(image):
    gray = ImageOps.grayscale(ImageOps.exif_transpose(image))
    if min(gray.size) < 4 or gray.width * gray.height > 12_000_000:
        raise ValueError("Supply a cropped, light-background glyph image.")
    array = np.asarray(gray)
    low, high = np.percentile(array, [5, 90]).astype(np.float32)
    if high - low < 1:
        raise ValueError("Image has insufficient contrast.")
    array = np.clip((array.astype(np.float32) - low) * 255 / (high - low), 0, 255).astype("uint8")
    ys, xs = np.where(array < 180)
    if len(xs) < 10 or (array < 180).mean() > .85:
        raise ValueError("Blank image or dark background unsupported.")
    crop = Image.fromarray(array).crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    scale = 84 / max(crop.size)
    crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (SIZE, SIZE), 255)
    canvas.paste(crop, ((SIZE - crop.width) // 2, (SIZE - crop.height) // 2))
    return np.asarray(canvas).copy()


def prepare(root=ROOT, batch_classes=32, dictionary_path=None, include_font_cmap=False):
    from fontTools.ttLib import TTFont

    dictionary_path = dictionary_path or p.DATA / "dictionary.json"
    if not 1 <= batch_classes <= 32:
        raise ValueError("Generate at most 32 character classes per batch.")
    if (root / "dataset.json").exists():
        metadata, *_ = load_dataset(root)
        if (metadata["dictionary_sha256"] != p.digest(dictionary_path)
                or metadata["font_sha256"] != p.digest(FONT)):
            raise ValueError("Dictionary or font changed; use a new --root for a new vocabulary snapshot.")
        p.emit({"status": "existing_dataset_hashes_verified", "root": str(root)})
        return
    if root.exists() and any(root.iterdir()):
        raise ValueError("Partial or existing dataset found; choose a new --root to preserve it.")
    root.mkdir(parents=True, exist_ok=True)
    dictionary = p.read_json(dictionary_path)
    heads = {row["character"] for row in dictionary["characters"]}
    words = dictionary["words"]
    symbols = sorted(heads | set("".join(row["tangut_text"] for row in words)), key=ord)
    if any(len(c) != 1 or not (0x17000 <= ord(c) <= 0x18D8F) for c in symbols):
        raise ValueError("Unexpected symbol outside the Tangut vocabulary; inspect before training.")
    provenance = p.read_json(p.ARTIFACTS / "provenance.json")
    if p.digest(FONT) != provenance["font"]["sha256"]:
        raise ValueError("Font provenance hash mismatch.")
    with TTFont(FONT) as font:
        cmap = font.getBestCmap()
        missing = [f"U+{ord(c):X}" for c in symbols if cmap.get(ord(c), ".notdef") == ".notdef"]
        font_symbols = sorted(chr(codepoint) for codepoint, name in cmap.items()
                              if 0x17000 <= codepoint <= 0x18D8F and name != ".notdef")
    if missing:
        raise ValueError(f"Missing font glyphs: {missing}")
    empty_font_symbols = []
    if include_font_cmap:
        visible_font_symbols = []
        font = ImageFont.truetype(str(FONT), 128)
        for character in font_symbols:
            canvas = Image.new("L", (200, 200), 255)
            ImageDraw.Draw(canvas).text((100, 100), character, font=font, fill=0, anchor="mm")
            try:
                normalized(canvas)
                visible_font_symbols.append(character)
            except ValueError:
                empty_font_symbols.append(f"U+{ord(character):X}")
        invisible_dictionary_symbols = sorted(set(symbols) - set(visible_font_symbols), key=ord)
        if invisible_dictionary_symbols:
            codes = [f"U+{ord(character):X}" for character in invisible_dictionary_symbols]
            raise ValueError(f"Dictionary glyphs are not visibly rendered by the verified font: {codes}")
        symbols = sorted(set(symbols) | set(visible_font_symbols), key=ord)
    source_symbols = heads | set("".join(row["tangut_text"] for row in words))
    classes = [{"index": i, "character": c, "unicode": f"U+{ord(c):X}",
                "has_head_entry": c in heads,
                "label_origin": "dictionary_or_word_corpus" if c in source_symbols else "font_cmap_synthetic_only"}
               for i, c in enumerate(symbols)]
    p.write_json(root / "classes.json", classes)
    class_index = {row["character"]: row["index"] for row in classes}
    lexicon = [{"text": row["tangut_text"], "indices": [class_index[c] for c in row["tangut_text"]]}
               for row in words]
    p.write_json(root / "lexicon.json", lexicon)
    font = ImageFont.truetype(str(FONT), 128)
    shards = []
    glyph_hashes = {}
    for start in range(0, len(classes), batch_classes):
        base, sanity, labels = [], [], []
        for row in classes[start:start + batch_classes]:
            canvas = Image.new("L", (200, 200), 255)
            ImageDraw.Draw(canvas).text((100, 100), row["character"], font=font, fill=0, anchor="mm")
            base_image = normalized(canvas)
            glyph_hashes.setdefault(hashlib.sha256(base_image.tobytes()).hexdigest(), []).append(row["unicode"])
            base.append(base_image)
            # Same-font checks only: fixed distortions, explicitly not independent tests.
            for angle, blur in [(-6, .20), (0, .35), (6, .10)]:
                image = canvas.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
                sanity.append(normalized(image.filter(ImageFilter.GaussianBlur(blur))))
            labels.append(row["index"])
        relative = f"batch_{len(shards) + 1:03d}.npz"
        np.savez_compressed(root / relative, base=np.stack(base), sanity=np.stack(sanity),
                            labels=np.asarray(labels, dtype=np.int64), sanity_labels=np.repeat(labels, 3))
        shards.append({"file": relative, "sha256": p.digest(root / relative), "classes": len(labels)})
        p.emit({"status": "small_batch_prepared", "batch": len(shards), "classes_in_batch": len(labels),
                "classes_done": start + len(labels), "classes_total": len(classes)})
    collisions = [group for group in glyph_hashes.values() if len(group) > 1]
    p.write_json(root / "dataset.json", {
        "schema": "xiazi-full-vocabulary-v1", "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "dictionary_sha256": p.digest(dictionary_path), "font_sha256": p.digest(FONT),
        "classes_sha256": p.digest(root / "classes.json"), "lexicon_sha256": p.digest(root / "lexicon.json"),
        "classes": len(classes), "head_entries": len(heads), "word_entries": len(words),
        "word_only_classes": len(set("".join(row["tangut_text"] for row in words)) - heads),
        "font_only_classes": len(set(symbols) - source_symbols),
        "font_cmap_classes": len(font_symbols), "visible_font_cmap_classes": len(visible_font_symbols) if include_font_cmap else 0,
        "font_cmap_empty_glyphs": empty_font_symbols, "include_font_cmap": include_font_cmap,
        "input_size": SIZE,
        "base_glyphs": len(classes), "synthetic_sanity_images": len(classes) * 3,
        "batch_classes_limit": batch_classes, "shards": shards,
        "identical_normalized_glyph_groups": collisions,
        "preprocessing": "fit_v3_96", "font_missing": [],
        "real_photo_accuracy": None, "sanity_is_independent_test": False,
        "limitation": LIMITATION,
    })


def load_dataset(root=ROOT):
    metadata = p.read_json(root / "dataset.json")
    for filename, key in [("classes.json", "classes_sha256"), ("lexicon.json", "lexicon_sha256")]:
        if p.digest(root / filename) != metadata[key]:
            raise ValueError(f"Dataset identity mismatch: {filename}")
    bases, checks, labels, check_labels = [], [], [], []
    for row in metadata["shards"]:
        if p.digest(root / row["file"]) != row["sha256"]:
            raise ValueError(f"Corrupt data shard: {row['file']}")
        with np.load(root / row["file"], allow_pickle=False) as shard:
            bases.append(shard["base"])
            checks.append(shard["sanity"])
            labels.append(shard["labels"])
            check_labels.append(shard["sanity_labels"])
    base, sanity, y, sy = map(np.concatenate, (bases, checks, labels, check_labels))
    if (len(base) != metadata["classes"] or len(sanity) != metadata["synthetic_sanity_images"]
            or not np.array_equal(y, np.arange(metadata["classes"]))
            or not np.array_equal(sy, np.repeat(y, 3))):
        raise ValueError("Dataset class coverage or ordering mismatch.")
    return metadata, base, sanity, y, sy


def make_model(classes):
    from torch import nn

    return nn.Sequential(
        nn.Conv2d(1, 16, 5, padding=2), nn.ReLU(), nn.MaxPool2d(2),
        nn.Conv2d(16, 32, 5, padding=2), nn.ReLU(), nn.MaxPool2d(2),
        nn.Conv2d(32, 48, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
        nn.AvgPool2d(3), nn.Flatten(), nn.Linear(48 * 4 * 4, 512),
        nn.ReLU(), nn.Linear(512, classes),
    )


def augment(batch):
    import torch
    from torch.nn import functional as f

    n = len(batch)
    angles = torch.empty(n, device=batch.device).uniform_(-.105, .105)
    scale = torch.empty(n, device=batch.device).uniform_(.94, 1.06)
    theta = torch.zeros(n, 2, 3, device=batch.device)
    theta[:, 0, 0] = theta[:, 1, 1] = angles.cos() * scale
    theta[:, 0, 1] = -angles.sin() * scale
    theta[:, 1, 0] = angles.sin() * scale
    theta[:, :, 2].uniform_(-.035, .035)
    grid = f.affine_grid(theta, batch.shape, align_corners=False)
    return f.grid_sample(batch, grid, align_corners=False, padding_mode="zeros")


def score(model, images, labels, batch_size=256):
    import torch

    correct1 = correct3 = 0
    per_class = torch.zeros(model[-1].out_features, dtype=torch.long, device=images.device)
    model.eval()
    with torch.inference_mode():
        for start in range(0, len(labels), batch_size):
            y = labels[start:start + batch_size]
            indices = model(images[start:start + batch_size]).topk(3, dim=1).indices
            matches = indices[:, 0] == y
            correct1 += matches.sum().item()
            correct3 += (indices == y[:, None]).any(1).sum().item()
            per_class.scatter_add_(0, y, matches.long())
    return {"samples": len(labels), "top1_count": correct1, "top3_count": correct3,
            "top1_fraction": correct1 / len(labels), "top3_fraction": correct3 / len(labels),
            "class_top1_counts": per_class.cpu().tolist()}


def train(root, run, epochs=70, views=12, batch_size=192):
    import torch

    if epochs < 1 or views < 1 or batch_size < 1:
        raise ValueError("epochs, views and batch size must be positive.")
    device = p.resolve_device("cuda")
    run.mkdir(parents=True, exist_ok=False)
    metadata, bases, checks, labels, check_labels = load_dataset(root)
    torch.set_num_threads(4)
    torch.manual_seed(2026)
    torch.cuda.manual_seed_all(2026)
    torch.backends.cudnn.benchmark = False
    x = torch.from_numpy(1 - bases[:, None].astype(np.float32) / 255).to(device)
    sx = torch.from_numpy(1 - checks[:, None].astype(np.float32) / 255).to(device)
    y = torch.from_numpy(labels).to(device)
    sy = torch.from_numpy(check_labels).to(device)
    classes = p.read_json(root / "classes.json")
    model = make_model(len(classes)).to(device)
    original = torch.load(SOURCE, map_location="cpu", weights_only=True)
    if original.get("architecture") != "lenet_style_v1":
        raise ValueError("Unexpected transfer checkpoint architecture.")
    transferred = [key for key in original["state_dict"] if key.split(".")[0] in {"0", "3", "6"}]
    model.load_state_dict({key: original["state_dict"][key] for key in transferred}, strict=False)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.002, weight_decay=.0001)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, epochs, eta_min=.00003)
    history, best, best_epoch = [], -1.0, 0
    torch.cuda.reset_peak_memory_stats(device)
    started = time.perf_counter()
    p.emit({"status": "full_vocabulary_gpu_training_start", "device": str(device),
            "gpu": torch.cuda.get_device_name(device), "classes": len(classes), "epochs": epochs,
            "views_per_class_per_epoch": views, "source_checkpoint_sha256": p.digest(SOURCE),
            "transferred_parameters": transferred})
    for epoch in range(1, epochs + 1):
        model.train()
        total_loss, total_correct, samples = 0.0, 0, 0
        order = torch.randperm(len(x) * views, device=device) % len(x)
        for start in range(0, len(order), batch_size):
            indices = order[start:start + batch_size]
            images = augment(x[indices])
            target = y[indices]
            optimizer.zero_grad(set_to_none=True)
            logits = model(images)
            loss = torch.nn.functional.cross_entropy(logits, target)
            if not torch.isfinite(loss):
                raise RuntimeError("Non-finite training loss; original model is preserved.")
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * len(indices)
            total_correct += (logits.argmax(1) == target).sum().item()
            samples += len(indices)
        row = {"epoch": epoch, "train_loss": total_loss / samples,
               "train_top1": total_correct / samples, "learning_rate": optimizer.param_groups[0]["lr"]}
        scheduler.step()
        if epoch == 1 or epoch % 5 == 0 or epoch == epochs:
            metrics = score(model, sx, sy)
            row["synthetic_dev_top1"] = metrics["top1_fraction"]
            row["synthetic_dev_top3"] = metrics["top3_fraction"]
            if metrics["top1_fraction"] > best:
                best, best_epoch = metrics["top1_fraction"], epoch
                torch.save({"architecture": "lenet_full_vocab_96_v1", "state_dict": {k: v.cpu() for k, v in model.state_dict().items()},
                            "classes": classes, "classes_sha256": metadata["classes_sha256"],
                            "dataset_sha256": p.digest(root / "dataset.json"), "preprocessing": "fit_v3_96",
                            "input_size": SIZE, "selected_epoch": epoch, "limitation": LIMITATION}, run / "model.pt")
            row["elapsed_seconds"] = time.perf_counter() - started
            p.emit(row)
        history.append(row)
        p.write_json(run / "training_progress.json", {"status": "training", "epoch": epoch,
                     "epochs": epochs, "classes": len(classes), "best_epoch": best_epoch,
                     "best_same_font_dev_top1": best, "history": history,
                     "real_photo_accuracy": None})
    selected = torch.load(run / "model.pt", map_location=device, weights_only=True)
    model.load_state_dict(selected["state_dict"])
    metrics = score(model, sx, sy)
    base_metrics = score(model, x, y)
    report = {"status": "full_vocabulary_synthetic_training_completed",
              "created_at_utc": datetime.now(timezone.utc).isoformat(), "device": str(device),
              "gpu": torch.cuda.get_device_name(device), "torch": torch.__version__,
              "model_device": str(next(model.parameters()).device), "training_batch_device": str(device),
              "classes": len(classes), "dictionary_head_entries": metadata["head_entries"],
              "word_entries": metadata["word_entries"], "word_only_classes": metadata["word_only_classes"],
              "base_glyphs": len(x), "synthetic_samples_per_epoch": len(x) * views,
              "epochs_completed": epochs, "selected_epoch": best_epoch,
              "preprocessing": "fit_v3_96", "input_size": SIZE,
              "source_checkpoint_sha256": p.digest(SOURCE), "transferred_parameters": transferred,
              "dataset_sha256": p.digest(root / "dataset.json"), "model_sha256": p.digest(run / "model.pt"),
              "synthetic_development": metrics, "canonical_font_check": base_metrics,
              "checkpoint_selection": "Best same-font synthetic development top1; not independent evaluation",
              "identical_normalized_glyph_groups": metadata["identical_normalized_glyph_groups"],
              "history": history, "elapsed_seconds": time.perf_counter() - started,
              "peak_allocated_gpu_bytes": torch.cuda.max_memory_allocated(device),
              "real_photo_accuracy": None, "ascend_deployment_verified": False,
              "word_sequence_model_trained": False, "limitation": LIMITATION}
    p.write_json(run / "training_report.json", report)
    p.write_json(run / "training_progress.json", {"status": "completed", "epoch": epochs,
                 "epochs": epochs, "classes": len(classes), "best_epoch": best_epoch,
                 "real_photo_accuracy": None})
    p.emit({"status": report["status"], "classes": len(classes), "epochs": epochs,
            "same_font_dev_top1": metrics["top1_fraction"], "same_font_dev_top3": metrics["top3_fraction"],
            "canonical_font_top1": base_metrics["top1_fraction"], "run": str(run),
            "real_photo_accuracy": None})


def split_line(image, direction="horizontal"):
    gray = ImageOps.grayscale(ImageOps.exif_transpose(image))
    if min(gray.size) < 4 or gray.width * gray.height > 12_000_000:
        raise ValueError("Supply a clear cropped word line, not a page.")
    array = np.asarray(gray)
    low, high = np.percentile(array, [5, 95]).astype(np.float32)
    if high - low < 1:
        raise ValueError("No readable word-line contrast.")
    mask = (array.astype(np.float32) - low) / (high - low) < .65
    if mask.mean() > .85:
        raise ValueError("Dark background unsupported.")
    horizontal = direction == "horizontal"
    projection = mask.any(axis=0 if horizontal else 1)
    # Only clear, spaced, single lines are supported; segmentation is a hypothesis.
    minimum_gap = max(2, round((gray.height if horizontal else gray.width) * .07))
    occupied = np.flatnonzero(projection)
    if len(occupied) < 2:
        raise ValueError("Empty word line.")
    boundaries = np.flatnonzero(np.diff(occupied) > minimum_gap) + 1
    groups = np.split(occupied, boundaries)
    if not 1 <= len(groups) <= 32:
        raise ValueError("Ambiguous line segmentation; use separately cropped glyph images.")
    boxes = [(max(0, int(group[0]) - 1), 0, min(gray.width, int(group[-1]) + 2), gray.height)
             if horizontal else (0, max(0, int(group[0]) - 1), gray.width, min(gray.height, int(group[-1]) + 2))
             for group in groups]
    return [gray.crop(box) for box in boxes], boxes


def resolve_root(checkpoint, root=None):
    candidates = [Path(root)] if root is not None else [LATEST_ROOT, ROOT]
    for candidate in candidates:
        if ((candidate / "dataset.json").is_file()
                and p.digest(candidate / "dataset.json") == checkpoint.get("dataset_sha256")):
            return candidate
    raise ValueError("No vocabulary snapshot matches the checkpoint dataset identity.")


def predict(paths, checkpoint_path, root=None, direction=None, device_name="cuda", polarity="auto"):
    import torch

    device = p.resolve_device(device_name)
    torch.set_num_threads(4)
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    root = resolve_root(checkpoint, root)
    classes = p.read_json(root / "classes.json")
    if (checkpoint.get("architecture") != "lenet_full_vocab_96_v1"
            or checkpoint.get("classes") != classes
            or checkpoint.get("classes_sha256") != p.digest(root / "classes.json")
            or checkpoint.get("preprocessing") != "fit_v3_96"):
        raise ValueError("Class identities or preprocessing do not match checkpoint.")
    if direction and len(paths) != 1:
        raise ValueError("Line segmentation accepts one image at a time.")
    images, boxes, polarity_records = [], None, []
    for path in paths:
        with Image.open(path) as image:
            image, polarity_record = input_polarity(image, polarity)
            polarity_records.append(polarity_record)
            if direction:
                images, boxes = split_line(image, direction)
            else:
                images.append(ImageOps.exif_transpose(image).convert("L").copy())
    # Build NCHW directly; NumPy [:, None] can leave a zero channel stride,
    # which is unsafe for some downstream CUDA image operators.
    pixels = np.stack([1 - normalized(image).astype(np.float32) / 255 for image in images]).reshape(-1, 1, SIZE, SIZE)
    model = make_model(len(classes)).to(device).eval()
    model.load_state_dict(checkpoint["state_dict"])
    with torch.inference_mode():
        logits = model(torch.from_numpy(pixels).to(device))
        log_probs = logits.log_softmax(1).cpu().numpy()
    candidates = []
    for probs in log_probs:
        indices = np.argsort(-probs)[:5]
        candidates.append([{"unicode": classes[i]["unicode"], "character": classes[i]["character"],
                            "uncalibrated_model_score": float(np.exp(probs[i])),
                            "has_head_entry": classes[i]["has_head_entry"]} for i in indices])
    text = "".join(items[0]["character"] for items in candidates)
    lexicon = p.read_json(root / "lexicon.json")
    word_candidates = []
    if len(images) > 1:
        top_sets = [set(np.argsort(-probs)[:5].tolist()) for probs in log_probs]
        for word in lexicon:
            indices = word["indices"]
            if len(indices) == len(images) and all(index in top_sets[i] for i, index in enumerate(indices)):
                word_candidates.append({"text": word["text"],
                                        "mean_log_score": float(np.mean([log_probs[i, index] for i, index in enumerate(indices)]))})
        word_candidates.sort(key=lambda row: row["mean_log_score"], reverse=True)
    result = {"status": "experimental_candidates_only", "device": str(device),
              "classes": len(classes), "top1_text": text, "glyph_candidates": candidates,
              "input_polarity": polarity_records,
              "exact_word_in_lexicon": any(word["text"] == text for word in lexicon),
              "lexicon_candidates": word_candidates[:5], "lexicon_is_language_model": False,
              "segmentation_boxes": boxes, "segmentation_verified": False if boxes else None,
              "requires_manual_verification": True, "real_photo_accuracy": None,
              "word_sequence_model_trained": False, "score_is_calibrated_confidence": False,
              "limitation": LIMITATION}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--batch-classes", type=int, default=32)
    prep.add_argument("--dictionary", type=Path)
    training = commands.add_parser("train")
    training.add_argument("--run-dir", type=Path, required=True)
    training.add_argument("--epochs", type=int, default=70)
    training.add_argument("--views", type=int, default=12)
    training.add_argument("--batch-size", type=int, default=192)
    prediction = commands.add_parser("predict")
    prediction.add_argument("images", type=Path, nargs="+")
    prediction.add_argument("--checkpoint", type=Path, required=True)
    prediction.add_argument("--direction", choices=["horizontal", "vertical"])
    prediction.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    prediction.add_argument("--output", type=Path)
    prediction.add_argument("--polarity", choices=["auto", "dark_on_light", "light_on_dark"], default="auto")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.root or ROOT, args.batch_classes, args.dictionary)
    elif args.command == "train":
        train(args.root or ROOT, args.run_dir, args.epochs, args.views, args.batch_size)
    else:
        result = predict(args.images, args.checkpoint, args.root, args.direction, args.device, args.polarity)
        if args.output:
            p.write_json(args.output, result)
        p.emit(result)
