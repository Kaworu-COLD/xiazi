"""Twenty-class synthetic-only Tangut OCR experiment; no real-image claims."""

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

HERE = (Path(sys._MEIPASS) / "ocr_prototype" if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
PROJECT = HERE.parent
DATA = PROJECT / "outputs/tangut_data"
ARTIFACTS = HERE / "artifacts"
SIZE = 64
LIMITATION = "Synthetic, single-font, 20-class prototype only. Scores are uncalibrated; no real-photo or inscription accuracy has been measured."


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def normalize(image, version="legacy_v1"):
    """Normalize a single dark glyph on a light background, not a full page."""
    if version not in {"legacy_v1", "fit_v2", "fit_v3"}:
        raise ValueError("Unknown preprocessing version")
    gray = ImageOps.grayscale(ImageOps.exif_transpose(image))
    if min(gray.size) < 4 or max(gray.size) > 20000:
        raise ValueError("Invalid image size; supply one cropped glyph.")
    array = np.asarray(gray)
    if version == "fit_v3":
        # Stretch luminance percentiles to normalize grey backgrounds and contrast.
        low, high = np.percentile(array, [5, 90]).astype(np.float32)
        if high - low < 1:
            raise ValueError("Image has insufficient contrast; supply a clearer glyph photo.")
        array = np.clip((array.astype(np.float32) - low) * (255.0 / (high - low)), 0, 255).astype(np.uint8)
        gray = Image.fromarray(array)
    mask = array < 180
    ys, xs = np.where(mask)
    if len(xs) < 10:
        raise ValueError("Blank or nearly blank image; supply one cropped glyph.")
    if mask.mean() > 0.85:
        raise ValueError("Dark background unsupported; use a light-background glyph crop.")
    crop = gray.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    if version in {"fit_v2", "fit_v3"}:
        # A single glyph must occupy the same input scale regardless of scan resolution.
        scale = (SIZE - 12) / max(crop.size)
        crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.Resampling.LANCZOS)
    else:
        crop.thumbnail((SIZE - 12, SIZE - 12), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (SIZE, SIZE), 255)
    canvas.paste(crop, ((SIZE - crop.width) // 2, (SIZE - crop.height) // 2))
    return canvas


def pixels(image, version="legacy_v1"):
    return (1.0 - np.asarray(normalize(image, version), dtype=np.float32) / 255.0)[None, :, :]


def render_glyph(font_path, character):
    font = ImageFont.truetype(str(font_path), 100)
    canvas = Image.new("L", (200, 200), 255)
    ImageDraw.Draw(canvas).text((100, 100), character, font=font, fill=0, anchor="mm")
    return normalize(canvas)


def initialize():
    from fontTools.ttLib import TTFont

    if (ARTIFACTS / "classes.json").exists():
        raise ValueError("Already initialized; refusing to replace class identities.")
    progress = read_json(DATA / "progress.json")
    assets = Path(progress["baseline_source_directory"]).parent / "夏字_离线词典/xiazi/assets"
    source = assets / "NotoSerifTangut-Regular.ttf"
    metadata = read_json(assets / "font-source.json")
    assert digest(source) == metadata["sha256"], "Font hash mismatch"
    license_text = (assets / "FONT-LICENSE.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text
    font = TTFont(source)
    cmap = font.getBestCmap()
    seeds = [json.loads(line) for line in (DATA / "ocr_samples_v1/classes.jsonl").read_text(encoding="utf-8").splitlines() if line]
    selected = seeds[:20]
    assert len(selected) == 20 and len({x["class_id"] for x in selected}) == 20
    assert all(ord(x["character"]) in cmap and cmap[ord(x["character"])] != ".notdef" for x in selected)
    font.close()
    destination = ARTIFACTS / "font"
    destination.mkdir(parents=True, exist_ok=True)
    for name in ["NotoSerifTangut-Regular.ttf", "FONT-LICENSE.txt", "font-source.json"]:
        shutil.copy2(assets / name, destination / name)
    classes = [{"index": i, "unicode": row["class_id"], "character": row["character"],
                "dictionary_source_ids": row["source_record_ids"], "label_origin": "Unicode font cmap, not photo transcription"}
               for i, row in enumerate(selected)]
    write_json(ARTIFACTS / "classes.json", classes)
    write_json(ARTIFACTS / "provenance.json", {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "data_kind": "synthetic_font_rendering_only", "font": metadata,
        "font_license": "SIL Open Font License 1.1; license and unmodified font retained",
        "font_license_sha256": digest(destination / "FONT-LICENSE.txt"),
        "dictionary_sha256_at_selection": digest(DATA / "dictionary.json"),
        "real_dictionary_or_photo_pixels_used": False,
        "teacher_approval_required": False,
        "evaluation_policy": "train and synthetic_sanity share font origins; sanity is NOT an independent dev/test set. No real test set exists.",
        "limitation": LIMITATION,
    })
    emit({"status": "initialized", "classes": len(classes), "font_sha256": digest(source)})


def generate(batch):
    classes = read_json(ARTIFACTS / "classes.json")
    font_path = ARTIFACTS / "font/NotoSerifTangut-Regular.ttf"
    provenance = read_json(ARTIFACTS / "provenance.json")
    assert digest(font_path) == provenance["font"]["sha256"]
    manifest_path = ARTIFACTS / f"batches/batch_{batch:03d}.json"
    if manifest_path.exists():
        old = read_json(manifest_path)
        assert all(digest(ARTIFACTS / row["image"]) == row["sha256"] for row in old["samples"])
        emit({"status": "already_generated_no_changes", "batch": batch})
        return
    rows = []
    for cls in classes[(batch - 1) * 5:batch * 5]:
        base = render_glyph(font_path, cls["character"])
        for split, count in [("train", 20), ("synthetic_sanity", 5)]:
            for number in range(count):
                seed = 100000 + batch * 10000 + cls["index"] * 100 + number + (500000 if split != "train" else 0)
                rng = random.Random(seed)
                angle = rng.uniform(-9, 9)
                blur = rng.uniform(0.0, 0.45)
                glyph = base.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
                glyph = glyph.filter(ImageFilter.GaussianBlur(blur))
                noise = np.random.default_rng(seed).normal(0, 2, (SIZE, SIZE))
                glyph = Image.fromarray(np.clip(np.asarray(glyph).astype(float) + noise, 0, 255).astype("uint8"))
                relative = f"images/{split}/{cls['unicode']}_{number:03d}.png"
                path = ARTIFACTS / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                glyph.save(path)
                rows.append({"image": relative, "class_index": cls["index"], "unicode": cls["unicode"],
                             "split": split, "seed": seed, "angle": angle, "blur": blur,
                             "data_kind": "synthetic", "origin_group": f"NotoSerifTangut:{cls['unicode']}",
                             "sha256": digest(path)})
    write_json(manifest_path, {"batch": batch, "classes": 5, "samples": rows, "limitation": LIMITATION})
    emit({"status": "generated", "batch": batch, "classes": 5, "synthetic_images": len(rows)})


def dataset():
    manifests = sorted((ARTIFACTS / "batches").glob("batch_*.json"))
    assert len(manifests) == 4, "Generate all four small batches first."
    rows = [row for path in manifests for row in read_json(path)["samples"]]
    assert len(rows) == 500
    assert len({row["image"] for row in rows}) == len(rows)
    for row in rows:
        assert digest(ARTIFACTS / row["image"]) == row["sha256"], "Image hash mismatch"
    counts = Counter((row["class_index"], row["split"]) for row in rows)
    assert all(counts[i, "train"] == 20 and counts[i, "synthetic_sanity"] == 5 for i in range(20))
    return rows


def make_model():
    from torch import nn

    # Compact LeNet-style CNN: a pipeline baseline, not a pretrained OCR engine.
    return nn.Sequential(
        nn.Conv2d(1, 16, 5, padding=2), nn.ReLU(), nn.MaxPool2d(2),
        nn.Conv2d(16, 32, 5, padding=2), nn.ReLU(), nn.MaxPool2d(2),
        nn.Conv2d(32, 48, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2),
        nn.AvgPool2d(2), nn.Flatten(), nn.Linear(48 * 4 * 4, 128),
        nn.ReLU(), nn.Linear(128, 20),
    )


def tensor_data(rows, preprocessing="legacy_v1"):
    import torch

    images = []
    for row in rows:
        with Image.open(ARTIFACTS / row["image"]) as im:
            images.append(pixels(im, preprocessing))
    return torch.from_numpy(np.stack(images)), torch.tensor([row["class_index"] for row in rows])


def resolve_device(name):
    import torch

    if name not in {"auto", "cpu", "cuda"}:
        raise ValueError("Device must be auto, cpu, or cuda.")
    if name == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable. Use the GPU environment; no CPU fallback was performed.")
    return torch.device("cuda:0" if name != "cpu" and torch.cuda.is_available() else "cpu")


def train(epochs, device_name="auto", run_dir=None, preprocessing="legacy_v1"):
    import torch

    device = resolve_device(device_name)
    destination = run_dir if run_dir is not None else ARTIFACTS / "runs" / device.type
    destination.mkdir(parents=True, exist_ok=True)
    if (destination / "model.pt").exists() or (destination / "training_report.json").exists():
        raise ValueError("Run directory already contains a model or report; choose a new --run-dir to preserve results.")
    torch.set_num_threads(2)
    torch.manual_seed(2026)
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    gpu_info = {}
    if device.type == "cuda":
        torch.cuda.set_device(device)
        torch.cuda.reset_peak_memory_stats(device)
        gpu_info = {"name": torch.cuda.get_device_name(device),
                    "compute_capability": list(torch.cuda.get_device_capability(device)),
                    "cuda_runtime": torch.version.cuda, "compiled_arches": torch.cuda.get_arch_list()}
    emit({"status": "training_start", "requested_device": device_name, "selected_device": str(device), "gpu": gpu_info})
    rows = dataset()
    train_rows = [row for row in rows if row["split"] == "train"]
    sanity_rows = [row for row in rows if row["split"] == "synthetic_sanity"]
    x, y = tensor_data(train_rows, preprocessing)
    sx, sy = tensor_data(sanity_rows, preprocessing)
    loader = torch.utils.data.DataLoader(torch.utils.data.TensorDataset(x, y), batch_size=40, shuffle=True,
                                        pin_memory=device.type == "cuda")
    model = make_model().to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.001)
    history = []
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    started = time.perf_counter()
    batch_devices = set()
    for epoch in range(epochs):
        model.train()
        total = 0.0
        for batch_x, batch_y in loader:
            batch_x = batch_x.to(device, non_blocking=device.type == "cuda")
            batch_y = batch_y.to(device, non_blocking=device.type == "cuda")
            assert batch_x.device == next(model.parameters()).device == batch_y.device
            batch_devices.add(str(batch_x.device))
            optimizer.zero_grad()
            loss = torch.nn.functional.cross_entropy(model(batch_x), batch_y)
            loss.backward()
            optimizer.step()
            total += loss.item() * len(batch_y)
        history.append({"epoch": epoch + 1, "train_loss": total / len(y)})
        if epoch == 0 or (epoch + 1) % 5 == 0:
            emit(history[-1])
    model.eval()
    with torch.inference_mode():
        sx, sy = sx.to(device), sy.to(device)
        predictions = model(sx).topk(3, dim=1).indices
        sanity_top1 = (predictions[:, 0] == sy).float().mean().item()
        sanity_top3 = (predictions == sy[:, None]).any(dim=1).float().mean().item()
    if device.type == "cuda":
        torch.cuda.synchronize(device)
    elapsed = time.perf_counter() - started
    torch.save({"architecture": "lenet_style_v1", "state_dict": {key: value.cpu() for key, value in model.state_dict().items()},
                "classes": read_json(ARTIFACTS / "classes.json"), "input_size": SIZE,
                "preprocessing": preprocessing,
                "classes_sha256": digest(ARTIFACTS / "classes.json"), "limitation": LIMITATION}, destination / "model.pt")
    report = {
        "status": "synthetic_training_completed", "device": str(device), "torch": torch.__version__,
        "requested_device": device_name, "gpu": gpu_info, "batch_devices": sorted(batch_devices),
        "preprocessing": preprocessing,
        "model_device": str(next(model.parameters()).device), "training_and_sanity_seconds": elapsed,
        "peak_allocated_gpu_bytes": torch.cuda.max_memory_allocated(device) if device.type == "cuda" else 0,
        "epochs": epochs, "seed": 2026, "train_images": len(y), "synthetic_sanity_images": len(sy),
        "history": history, "synthetic_sanity_top1": sanity_top1, "synthetic_sanity_top3": sanity_top3,
        "independent_real_test_images": 0, "real_photo_accuracy": None,
        "synthetic_sanity_is_independent_test": False, "limitation": LIMITATION,
        "model_sha256": digest(destination / "model.pt"),
    }
    write_json(destination / "training_report.json", report)
    emit({"status": "training_completed", "device": str(device), "seconds": elapsed,
          "report": str(destination / "training_report.json"), "synthetic_sanity_top1": sanity_top1,
          "synthetic_sanity_top3": sanity_top3, "real_photo_accuracy": None})


def predict(image_path, output, device_name="cpu", checkpoint_path=None):
    import torch

    torch.set_num_threads(2)
    device = resolve_device(device_name)
    # Load only the local checkpoint created by this script, with safe weights loading.
    checkpoint = torch.load(checkpoint_path or ARTIFACTS / "model.pt", map_location="cpu", weights_only=True)
    assert checkpoint["architecture"] == "lenet_style_v1"
    assert checkpoint["classes_sha256"] == digest(ARTIFACTS / "classes.json")
    model = make_model().to(device)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    with Image.open(image_path) as im:
        x = torch.from_numpy(pixels(im, checkpoint.get("preprocessing", "legacy_v1")))[None, :].to(device)
    with torch.inference_mode():
        scores, indices = model(x).softmax(1).topk(3, dim=1)
    dictionary = {row["unicode"]: row for row in read_json(DATA / "dictionary.json")["characters"]}
    candidates = []
    for score, index in zip(scores[0].tolist(), indices[0].tolist()):
        cls = checkpoint["classes"][index]
        entry = dictionary[cls["unicode"]]
        candidates.append({"unicode": cls["unicode"], "character": cls["character"],
                           "uncalibrated_model_score": score, "definitions": entry["definitions"],
                           "source_records": [{k: row[k] for k in ["record_id", "source_id", "dictionary_entry_id", "pdf_page", "printed_page", "source_url"] if k in row}
                                              for row in entry["source_records"]]})
    result = {"status": "experimental_candidates_only", "input": str(image_path.resolve()),
              "device": str(device),
              "preprocessing": checkpoint.get("preprocessing", "legacy_v1"),
              "closed_set_classes": 20, "requires_manual_verification": True,
              "score_is_calibrated_confidence": False, "limitation": LIMITATION, "candidates": candidates}
    if output:
        write_json(output, result)
    emit(result)
    return result


def preview():
    classes = read_json(ARTIFACTS / "classes.json")
    canvas = Image.new("RGB", (900, 620), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 16)
    draw.text((20, 14), "SYNTHETIC ONLY | 20 classes | Noto Serif Tangut (OFL 1.1)", font=font, fill="black")
    for cls in classes:
        i = cls["index"]
        x, y = 20 + (i % 5) * 175, 60 + (i // 5) * 137
        draw.text((x, y), cls["unicode"], font=font, fill="black")
        im = render_glyph(ARTIFACTS / "font/NotoSerifTangut-Regular.ttf", cls["character"])
        canvas.paste(im.resize((92, 92)), (x + 22, y + 26))
    canvas.save(ARTIFACTS / "synthetic_preview.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    generate_cmd = commands.add_parser("generate")
    generate_cmd.add_argument("--batch", type=int, choices=range(1, 5), required=True)
    train_cmd = commands.add_parser("train")
    train_cmd.add_argument("--epochs", type=int, default=25)
    train_cmd.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    train_cmd.add_argument("--run-dir", type=Path)
    train_cmd.add_argument("--preprocessing", choices=["legacy_v1", "fit_v2", "fit_v3"], default="legacy_v1")
    predict_cmd = commands.add_parser("predict")
    predict_cmd.add_argument("image", type=Path)
    predict_cmd.add_argument("--output", type=Path)
    predict_cmd.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    predict_cmd.add_argument("--checkpoint", type=Path)
    commands.add_parser("preview")
    args = parser.parse_args()
    if args.command == "init":
        initialize()
    elif args.command == "generate":
        generate(args.batch)
    elif args.command == "train":
        if not 1 <= args.epochs <= 200:
            parser.error("epochs must be between 1 and 200")
        train(args.epochs, args.device, args.run_dir, args.preprocessing)
    elif args.command == "predict":
        predict(args.image, args.output, args.device, args.checkpoint)
    else:
        preview()


if __name__ == "__main__":
    main()
