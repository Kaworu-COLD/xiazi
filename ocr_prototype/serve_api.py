"""Loopback OCR with explicit-consent local correction storage and sourced reading."""

import argparse
import base64
import binascii
import copy
import io
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, urlsplit
import warnings
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

import pipeline as p
import full_vocab as fv
import page_ocr
from input_cleanup import ADAPTER as PAPER_ADAPTER, clean_paper
from dictionary_quality import clean_dictionary
from dictionary_search import DictionarySearch, SCRIPT_MODE
from sourced_lexicon import load_sourced_lexicon
from reliable_ocr import TemplateFusion, assess, MODES, ADAPTIVE_POLICY, SMALL_GLYPH_POLICY
from evidence_qa import EvidenceQA
from correction_store import CorrectionStore, image_digest
from region_tools import validate_boxes
from cloud_assistant import CloudAssistant
from maas_client import ConfigurationError, ServiceError
from web_access import RequestPolicy
from cloud_store import get_store

MAX_BODY = 8 * 1024 * 1024
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_PIXELS = 12_000_000
CACHEABLE_POST_ROUTES = frozenset({"/recognize"})
CACHE_KEY_VERSION = "ocr-v2"
CHECKPOINT = p.ARTIFACTS / "runs/gpu_latest_vocab_v9_500_v2/model.pt"
PREVIOUS_CHECKPOINT = p.ARTIFACTS / "runs/gpu_scan_domain_v8_500/model.pt"
LATEST_DICTIONARY = p.PROJECT / "outputs/tangut_data_quality/clean_v1/dictionary.json"
LEGACY_CHECKPOINT = p.ARTIFACTS / "runs/gpu_photo_fit_v3/model.pt"
APP_FILE = p.HERE / "web/index.html"
STATIC_ASSETS = {
    "/assets/NotoSerifTangut-Regular.ttf": (p.ARTIFACTS / "font/NotoSerifTangut-Regular.ttf", "font/ttf"),
    "/assets/FONT-LICENSE.txt": (p.ARTIFACTS / "font/FONT-LICENSE.txt", "text/plain; charset=utf-8"),
    "/assets/study.js": (p.HERE / "web/study.js", "text/javascript; charset=utf-8"),
    "/assets/study-assistant.js": (p.HERE / "web/study-assistant.js", "text/javascript; charset=utf-8"),
    "/assets/study-assistant.css": (p.HERE / "web/study-assistant.css", "text/css; charset=utf-8"),
    "/assets/upgrades.js": (p.HERE / "web/upgrades.js", "text/javascript; charset=utf-8"),
    "/assets/upgrades.css": (p.HERE / "web/upgrades.css", "text/css; charset=utf-8"),
    "/assets/assistant.js": (p.HERE / "web/assistant.js", "text/javascript; charset=utf-8"),
    "/assets/workbench.js": (p.HERE / "web/workbench.js", "text/javascript; charset=utf-8"),
    "/assets/workbench.css": (p.HERE / "web/workbench.css", "text/css; charset=utf-8"),
    "/assets/study.css": (p.HERE / "web/study.css", "text/css; charset=utf-8"),
    "/assets/study_lesson.json": (p.HERE / "web/study_lesson.json", "application/json; charset=utf-8"),
    **{f"/assets/study/heritage/{name}.jpg": (p.HERE / f"web/heritage/{name}.jpg", "image/jpeg")
       for name in ("western-xia-tombs", "baisikou-twin-pagodas", "khara-khoto", "liangzhou-stele")},
    **{f"/assets/study/head_{number}.png": (p.DATA / f"pdf/li2012/crops/head_{number}.png", "image/png")
       for number in range(1308, 1313)},
}
SEARCH_LIMIT = 30
SEARCH_QUERY_LIMIT = 80
SUPPLEMENT = p.PROJECT / "outputs/tangut_data_supplements/basic_001/manifest.json"
LATEST_SUPPLEMENT = p.PROJECT / "outputs/tangut_data_supplements/basic_100/manifest.json"
NEWEST_SUPPLEMENT = p.PROJECT / "outputs/tangut_data_supplements/basic_300/manifest.json"
DEFAULT_SUPPLEMENT = next((path for path in [NEWEST_SUPPLEMENT, LATEST_SUPPLEMENT, SUPPLEMENT]
                           if path.exists()), SUPPLEMENT)
SOURCED_LEXICON = p.PROJECT / "outputs/tangut_data_supplements/sourced_lexicon_013/manifest.json"
SOURCE_FIELDS = ("record_id", "legacy_record_id", "source_record_id", "source_id",
                 "dictionary_entry_id", "pdf_page", "printed_page", "source_url",
                 "source_title", "source_section", "gloss_scope", "review_status", "rights_status",
                 "source_transcription", "source_character_position", "source_gloss_en",
                 "gloss_zh_method", "chinese_gloss_is_source_verbatim",
                 "human_reviewed", "expert_reviewed", "training_approval_granted")


def load_dictionary_supplement(base, manifest_path):
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    manifest = p.read_json(manifest_path)
    if manifest.get("schema") != "xiazi-dictionary-supplement-v1":
        raise ValueError("Unsupported dictionary supplement.")
    if manifest.get("base_dictionary_sha256") != p.digest(p.DATA / "dictionary.json"):
        raise ValueError("Supplement base dictionary mismatch.")

    def verified_file(relative, expected):
        if not isinstance(relative, str) or not relative:
            raise ValueError("Invalid supplement file path.")
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file() or p.digest(path) != expected:
            raise ValueError("Supplement file identity mismatch.")
        return path

    for record in manifest["files"]:
        verified_file(record["path"], record["sha256"])
    dataset = p.read_json(verified_file(manifest["dictionary_file"], manifest["dictionary_sha256"]))
    batch = p.read_json(verified_file(manifest["batch_file"], manifest["batch_sha256"]))
    old = {row["unicode"]: row for row in base["characters"]}
    merged = {row["unicode"]: row for row in dataset["characters"]}
    additions = [row for row in dataset["characters"] if row["unicode"] not in old]
    batch_rows = batch["characters"]
    batch_codes = {row["unicode"] for row in batch_rows}
    if (dataset["words"] != base["words"]
            or len(merged) != len(dataset["characters"])
            or any(merged.get(code) != row for code, row in old.items())
            or batch_codes != set(merged) - set(old)
            or len(batch_rows) != len(batch_codes)
            or len(additions) != manifest["head_entries_added"]
            or batch.get("words") != []
            or manifest.get("word_entries_added") != 0):
        raise ValueError("Supplement must preserve base entries and words.")
    for row in batch_rows:
        if (len(row["character"]) != 1 or row["unicode"] != f"U+{ord(row['character']):X}"
                or merged[row["unicode"]]["source_records"] != [row]
                or row.get("review_status") != "visual_transcription_checked_not_expert_reviewed"
                or row.get("expert_reviewed") is not False
                or row.get("training_approval_granted") is not False):
            raise ValueError("Invalid supplement source or review state.")
        verified_file(row["page_image"], row["page_image_sha256"])
        verified_file(row["image_path"], row["image_sha256"])
    expected = dict(base["counts"], unique_characters=len(merged),
                    character_source_records=base["counts"]["character_source_records"] + len(additions))
    if dataset["counts"] != expected or manifest["counts"] != expected:
        raise ValueError("Supplement counts mismatch.")
    return dataset, {"batch_id": manifest["batch_id"], "head_entries_added": len(additions),
                     "dictionary_sha256": manifest["dictionary_sha256"],
                     "expert_reviewed": False, "training_approval_granted": False}


def decode_image(payload):
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object.")
    encoded = payload.get("image_base64")
    if not isinstance(encoded, str) or not encoded:
        raise ValueError("image_base64 must contain an encoded PNG or JPEG.")
    if len(encoded) > MAX_BODY:
        raise ValueError("Encoded image is too large.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image.") from exc
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Image exceeds 6 MiB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as original:
                if original.format not in {"PNG", "JPEG"}:
                    raise ValueError("Only PNG and JPEG are accepted.")
                if original.width * original.height > MAX_PIXELS:
                    raise ValueError("Image exceeds 12 million pixels; crop before upload.")
                upright = ImageOps.exif_transpose(original)
                if "A" in upright.getbands() or "transparency" in upright.info:
                    rgba = upright.convert("RGBA")
                    background = Image.new("RGBA", rgba.size, "white")
                    image = Image.alpha_composite(background, rgba).convert("RGB")
                else:
                    image = upright.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or oversized image.") from exc
    box = payload.get("bbox_xyxy")
    if box is not None:
        if not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box):
            raise ValueError("bbox_xyxy requires four integers in EXIF-upright coordinates.")
        if not (0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height):
            raise ValueError("Bounding box is empty or outside the upright image.")
        image = image.crop(box)
    return image


class Recognizer:
    def __init__(self, device_name="cuda", checkpoint_path=CHECKPOINT, supplement_path=None,
                 vocabulary_root=None, base_dictionary_only=False, load_retrieval=True,
                 sourced_lexicon_path=None, retrieval_bank_path=None):
        torch.set_num_threads(2)
        self.requested_device = device_name
        self.runtime_fallback = None
        self.retrieval_bank_path = retrieval_bank_path
        self.device = p.resolve_device(device_name)
        self.checkpoint_path = Path(checkpoint_path).resolve()
        self.model_sha256 = p.digest(self.checkpoint_path)
        checkpoint = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
        self.architecture = checkpoint.get("architecture")
        self.full_vocabulary = self.architecture == "lenet_full_vocab_96_v1"
        self.vocabulary_root = fv.resolve_root(checkpoint, vocabulary_root) if self.full_vocabulary else None
        self.training_dictionary_path = None
        classes_file = self.vocabulary_root / "classes.json" if self.full_vocabulary else p.ARTIFACTS / "classes.json"
        self.classes = p.read_json(classes_file)
        if checkpoint["classes"] != self.classes or checkpoint["classes_sha256"] != p.digest(classes_file):
            raise ValueError("Checkpoint class identities do not match.")
        if self.full_vocabulary:
            metadata = p.read_json(self.vocabulary_root / "dataset.json")
            self.training_dictionary_path = next((path for path in [p.DATA / "dictionary.json", LATEST_DICTIONARY]
                                                  if path.is_file() and p.digest(path) == metadata["dictionary_sha256"]), None)
            if (checkpoint.get("preprocessing") != "fit_v3_96"
                    or checkpoint.get("input_size") != fv.SIZE
                    or checkpoint.get("dataset_sha256") != p.digest(self.vocabulary_root / "dataset.json")
                    or metadata["classes_sha256"] != p.digest(classes_file)
                    or metadata["classes"] != len(self.classes)
                    or self.training_dictionary_path is None
                    or metadata["lexicon_sha256"] != p.digest(self.vocabulary_root / "lexicon.json")):
                raise ValueError("Full-vocabulary dataset, input size or preprocessing mismatch.")
            self.input_size = fv.SIZE
            self.model = fv.make_model(len(self.classes)).to(self.device)
        elif self.architecture == "lenet_style_v1" and checkpoint.get("preprocessing") in {"fit_v2", "fit_v3"}:
            self.input_size = 64
            self.model = p.make_model().to(self.device)
        else:
            raise ValueError("Unsupported model architecture or preprocessing.")
        self.preprocessing = checkpoint["preprocessing"]
        self.selected_epoch = checkpoint.get("selected_epoch")
        self.model_experiment = {
            key: checkpoint[key] for key in ("training_method", "base_selected_epoch",
                "photo_training_samples", "photo_training_classes", "photo_label_status",
                "production_replacement_validated") if key in checkpoint
        }
        self.model.load_state_dict(checkpoint["state_dict"])
        self.model.eval()
        dataset = p.read_json(p.DATA / "dictionary.json")
        self.dictionary_supplement = None
        if base_dictionary_only:
            supplement_path = None
        elif supplement_path is None and self.training_dictionary_path == LATEST_DICTIONARY:
            supplement_path = DEFAULT_SUPPLEMENT
        if supplement_path is not None:
            dataset, self.dictionary_supplement = load_dictionary_supplement(dataset, supplement_path)
        self.source_dictionary = {r["unicode"]: r for r in dataset["characters"]}
        self.source_words = dataset["words"]
        dataset, _, self.dictionary_quality = clean_dictionary(dataset)
        self.sourced_lexical_supplement = None
        if base_dictionary_only:
            sourced_lexicon_path = None
        elif (sourced_lexicon_path is None and self.training_dictionary_path == LATEST_DICTIONARY
              and supplement_path is not None
              and Path(supplement_path).resolve() == NEWEST_SUPPLEMENT.resolve()
              and SOURCED_LEXICON.is_file()):
            sourced_lexicon_path = SOURCED_LEXICON
        if sourced_lexicon_path is not None:
            dataset, self.sourced_lexical_supplement = load_sourced_lexicon(
                dataset, sourced_lexicon_path, LATEST_DICTIONARY)
            # Keep original raw records; only append the independently sourced additions.
            for row in dataset["characters"]:
                if row["unicode"] not in self.source_dictionary:
                    self.source_dictionary[row["unicode"]] = row
            self.dictionary_quality["counts"] = dataset["counts"]
        self.dictionary = {r["unicode"]: r for r in dataset["characters"]}
        self.words = dataset["words"]
        self.search_records = self.build_search_records(self.dictionary.values(), self.words)
        class_codes = {row["unicode"] for row in self.classes}
        for row in self.search_records:
            if row["kind"] == "character":
                row["ocr_class_in_checkpoint"] = row["unicode"] in class_codes
        self.search_index = DictionarySearch(self.search_records)
        self.lock = threading.Lock()
        if load_retrieval:
            self.fusion = TemplateFusion(self, retrieval_bank_path)
        else:
            if retrieval_bank_path is not None:
                raise ValueError("An explicit template bank requires load_retrieval=True.")
            self.fusion = None
        self.corrections = CorrectionStore()
        self.qa = EvidenceQA(p.read_json(p.HERE / "web/study_lesson.json"))
        self.assistant = CloudAssistant(self.qa, self.search_records, self.corrections, self.model_sha256)
        with torch.inference_mode():
            try:
                self.model(torch.zeros(1, 1, self.input_size, self.input_size, device=self.device))
            except RuntimeError as exc:
                if not self.is_cuda_failure(exc):
                    raise
                self.activate_cpu_fallback()

    def is_cuda_failure(self, error):
        return self.device.type == "cuda" and any(
            name in str(error).lower() for name in ("cuda", "cudnn", "cublas", "cusolver"))

    def activate_cpu_fallback(self):
        """Rebuild from verified files, without reading a failed CUDA context.

        The caller holds the inference lock (or is still initializing). A GPU
        tensor's .cpu() can fail too, so reload both weights and retrieval banks.
        Commit only after the complete CPU runtime passes its warmup.
        """
        if p.digest(self.checkpoint_path) != self.model_sha256:
            raise RuntimeError("Checkpoint changed; cannot recover inference with different weights.")
        checkpoint = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
        cpu = copy.copy(self)
        cpu.device = torch.device("cpu")
        cpu.model = fv.make_model(len(self.classes)) if self.full_vocabulary else p.make_model()
        cpu.model.load_state_dict(checkpoint["state_dict"])
        cpu.model.eval()
        cpu.fusion = TemplateFusion(cpu, self.retrieval_bank_path) if self.fusion is not None else None
        with torch.inference_mode():
            cpu.model(torch.zeros(1, 1, self.input_size, self.input_size))
        self.model, self.fusion, self.device = cpu.model, cpu.fusion, cpu.device
        self.runtime_fallback = "cuda_error"
        logging.warning("CUDA inference failed; reloaded the same checkpoint and retrieval banks on CPU.")

    def infer_batch(self, tensor, mode):
        # Keep the original batch on CPU so a device failure can retry it once.
        with self.lock, torch.inference_mode():
            try:
                return self.fusion.infer(self.model, tensor.to(self.device), mode)
            except RuntimeError as exc:
                if not self.is_cuda_failure(exc):
                    raise
            self.activate_cpu_fallback()
            return self.fusion.infer(self.model, tensor.to(self.device), mode)

    def health(self):
        class_codes = {row["unicode"] for row in self.classes}
        return {"status": "ready", "service": "xiazi-ocr-local-v2", "device": str(self.device),
                "requested_device": self.requested_device, "runtime_fallback": self.runtime_fallback,
                "closed_set_classes": len(self.classes), "preprocessing": self.preprocessing,
                "architecture": self.architecture, "input_size": self.input_size,
                "checkpoint_name": self.checkpoint_path.parent.name, "selected_epoch": self.selected_epoch,
                "vocabulary_snapshot": self.vocabulary_root.name if self.vocabulary_root else None,
                "dictionary_head_entries": len(self.dictionary), "word_entries": len(self.words),
                "dictionary_supplement": self.dictionary_supplement,
                "sourced_lexical_supplement": self.sourced_lexical_supplement,
                "dictionary_quality": self.dictionary_quality,
                "dictionary_search_script_mode": SCRIPT_MODE,
                "dictionary_heads_outside_ocr_classes": sum(code not in class_codes for code in self.dictionary),
                "classes_without_head_entry": sum(c["unicode"] not in self.dictionary for c in self.classes),
                "word_sequence_model_trained": False,
                "automatic_page_ocr": True, "page_character_limit": page_ocr.MAX_CHARACTERS,
                "page_detector": "opencv_adaptive_profile_small_incisions_v8",
                "input_polarity_modes": ["auto", "dark_on_light", "light_on_dark"],
                "input_adapter": "border_polarity_v1",
                "paper_input_cleanup": PAPER_ADAPTER,
                "template_fusion_available": self.fusion is not None and self.fusion.templates is not None,
                "adaptive_retrieval_available": self.fusion is not None and self.fusion.scan_features is not None,
                "adaptive_retrieval_policy": ADAPTIVE_POLICY,
                "small_glyph_retrieval_available": self.fusion is not None and self.fusion.small_glyph_features is not None,
                "small_glyph_retrieval_policy": SMALL_GLYPH_POLICY,
                "small_glyph_retrieval_unavailable_reason": (self.fusion.small_glyph_unavailable_reason if self.fusion else "retrieval_disabled"),
                "adaptive_retrieval_unavailable_reason": (self.fusion.adaptive_unavailable_reason if self.fusion else "retrieval_disabled"),
                "adaptive_retrieval_train_samples": (len(self.fusion.scan_labels) if self.fusion is not None and self.fusion.scan_labels is not None else 0),
                "template_bank_checkpoint_sha256": (self.fusion.metadata["checkpoint_sha256"]
                    if self.fusion is not None and self.fusion.metadata is not None else None),
                "model_experiment": self.model_experiment or None,
                "shape_descriptor": "gray_avg32_positive_channel_stride_v2",
                "rejection_policy": "heuristic_v1_not_calibrated",
                "validated_unknown_rejection": False,
                "evidence_qa": "extractive_not_generative",
                "corrections_storage": "explicit_consent_only_local_sqlite",
                "checkpoint_sha256": self.model_sha256, "uploads_saved": False,
                "real_photo_accuracy": None, "ascend_deployment_verified": False}

    @staticmethod
    def build_search_records(characters, words):
        records = []
        for entry in characters:
            records.append({"kind": "character", "text": entry["character"], "unicode": entry["unicode"],
                            "pronunciations": [item["text"] for item in entry.get("reconstructions") or []],
                            "definitions": [{"label": item.get("source_label", ""), "text": item.get("text", ""), "source_record_id": item.get("source_record_id"),
                                             "source_record_ids": item.get("source_record_ids") or [item.get("source_record_id")]}
                                           for item in entry.get("definitions") or []],
                            "source_records": [{key: source[key] for key in SOURCE_FIELDS if key in source}
                                               for source in entry.get("source_records") or []],
                            "quality_notes_zh": entry.get("quality_notes_zh", []),
                            "quality_status": entry.get("quality_status", "no_automatic_quality_flags"),
                            "gloss_categories": entry.get("gloss_categories", [])})
        for entry in words:
            definitions = []
            for item in entry.get("definitions") or []:
                text = item.get("shiyi") or item.get("text") or item.get("gloss") or ""
                if text:
                    definitions.append({"label": item.get("type", ""), "text": text, "part": item.get("part", []),
                                        "source_record_id": item.get("source_record_id"),
                                        "source_record_ids": item.get("source_record_ids") or [item.get("source_record_id")]})
            records.append({"kind": "word", "text": entry["tangut_text"], "unicode": " ".join(f"U+{ord(char):X}" for char in entry["tangut_text"]),
                            "pronunciations": [" ".join(item.get("tokens", [])) for item in entry.get("pronunciations") or []],
                            "definitions": definitions,
                            "source_records": [{key: source[key] for key in ["record_id", "source_id", "dictionary_entry_id", "pdf_page", "printed_page", "dictionary_citation_raw", "dictionary_volume_page_source_raw", "source_url", "review_status", "rights_status"] if key in source}
                                               for source in entry.get("source_records") or []],
                            "quality_notes_zh": entry.get("quality_notes_zh", []),
                            "quality_status": entry.get("quality_status", "no_automatic_quality_flags"),
                            "gloss_categories": entry.get("gloss_categories", [])})
        return records

    def search(self, query, offset=0, kind="all"):
        query = query.strip()
        if not query or len(query) > SEARCH_QUERY_LIMIT:
            raise ValueError(f"q must contain 1 to {SEARCH_QUERY_LIMIT} characters.")
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a nonnegative integer.")
        if kind not in {"all", "character", "word"}:
            raise ValueError("kind must be all, character or word.")
        matches, counts = self.search_index.find(query, kind)
        total = len(matches)
        return {"query": query, "kind": kind, "match_counts": counts, "total": total, "limit": SEARCH_LIMIT, "offset": offset,
                "dictionary_counts": {"characters": len(self.dictionary), "words": len(self.words)},
                "results": matches[offset:offset + SEARCH_LIMIT]}

    def recognize(self, payload):
        image = decode_image(payload)
        if payload.get("recognition_mode", "cnn") not in MODES or payload.get("rejection_mode", "standard") not in ("standard", "strict_shape"):
            raise ValueError("Invalid recognition or rejection mode.")
        pixels, polarity_record, cleanup = self.prepare_glyph(image, payload.get("polarity", "auto"))
        tensor = torch.from_numpy(pixels)[None, :]
        pairs, retrieval = self.infer_batch(tensor, payload.get("recognition_mode", "cnn"))[0]
        candidates = self.candidate_records(pairs)
        return {"status": "experimental_candidates_only", "device": str(self.device),
                "checkpoint_sha256": self.model_sha256, "preprocessing": self.preprocessing,
                "closed_set_classes": len(self.classes), "requires_manual_verification": True,
                "word_sequence_model_trained": False,
                "input_polarity": polarity_record,
                "input_cleanup": cleanup,
                "score_is_calibrated_confidence": False, "input_crop_size": list(image.size),
                "uncertainty": assess(pairs, retrieval, pixels, payload.get("rejection_mode", "standard")),
                "unknown_character_rejection_supported": False, "candidates": candidates}

    def prepare_glyph(self, image, polarity):
        """Share single-crop processing with user-specified regions.

        A bright photograph background does not determine the polarity of an
        inscription on a dark object inside it. Inspect the original crop.
        """
        prepared, polarity_record = fv.input_polarity(image, polarity)
        cleanup = {"applied": False}
        if self.full_vocabulary:
            prepared, cleanup = clean_paper(prepared)
        pixels = (1 - fv.normalized(prepared).astype(np.float32) / 255)[None] if self.full_vocabulary else p.pixels(prepared, self.preprocessing)
        return pixels, polarity_record, cleanup

    def candidate_records(self, pairs):
        candidates = []
        for index, score in pairs:
            if not math.isfinite(score):
                raise RuntimeError("Non-finite model score.")
            cls = self.classes[index]
            entry = self.dictionary.get(cls["unicode"])
            synthetic_only = cls.get("label_origin") == "font_cmap_synthetic_only"
            candidates.append({"unicode": cls["unicode"], "character": cls["character"],
                               "has_head_entry": entry is not None,
                               "dictionary_status": ("head_entry_available" if entry else
                                                      "font_synthetic_only_no_dictionary_evidence" if synthetic_only else
                                                      "word_examples_only_no_head_definition"),
                               "evidence_note_zh": ("此字仅由字体字形生成合成训练样本，当前词典无字头释义或真实图像标签。"
                                                    if synthetic_only else None),
                               "uncalibrated_model_score": score, "definitions": entry["definitions"] if entry else [],
                               "quality_notes_zh": entry.get("quality_notes_zh", []) if entry else [],
                               "source_records": [{k: r[k] for k in SOURCE_FIELDS if k in r}
                                                  for r in (entry["source_records"] if entry else [])]})
        return candidates

    def recognize_regions(self, payload):
        # Keep the full image for evidence signatures; never sign a crop as a page.
        if payload.get('bbox_xyxy') is not None:
            raise ValueError('Send the full input image and boxes, not bbox_xyxy.')
        image = decode_image(payload)
        boxes = validate_boxes(payload, image.size)
        if payload.get('recognition_mode', 'cnn') not in MODES or payload.get('rejection_mode', 'standard') not in ('standard', 'strict_shape'):
            raise ValueError('Invalid recognition or rejection mode.')
        if payload.get('direction', 'auto') not in ('auto', 'horizontal', 'vertical') or payload.get('polarity', 'auto') not in ('auto', 'dark_on_light', 'light_on_dark'):
            raise ValueError('Invalid direction or polarity.')
        # The boxes already locate each glyph. Do not replace original pixels
        # with a detection mask or infer the crop's polarity from the whole page.
        results = self.infer_regions(image, [{'bbox_xyxy': box, 'line_index': 0} for box in boxes],
                                     payload, prepare_crops=True)
        digest = image_digest(image)
        for item in results:
            item['observation'] = self.corrections.observation(digest, item['bbox_xyxy'], item['candidates'], self.model_sha256)
        return {'characters': results, 'image_size': list(image.size), 'checkpoint_sha256': self.model_sha256,
                'requires_manual_verification': True, 'edited_boxes': True, 'uploads_saved': False}

    def infer_regions(self, prepared, regions, payload, *, prepare_crops=False):
        results, pending = [], []
        for index, region in enumerate(regions):
            item = dict(region, index=index, candidates=[], status='needs_review', requires_manual_verification=True)
            results.append(item)
            try:
                crop = prepared.crop(region['bbox_xyxy'])
                if prepare_crops:
                    pixels, item['input_polarity'], item['input_cleanup'] = self.prepare_glyph(
                        crop, payload.get('polarity', 'auto'))
                else:
                    pixels = ((1 - fv.normalized(crop).astype(np.float32) / 255)[None]
                              if self.full_vocabulary else p.pixels(crop, self.preprocessing))
            except ValueError as exc:
                item['error'] = str(exc)
                continue
            pending.append((item, pixels))
        for start in range(0, len(pending), 32):
            batch = pending[start:start + 32]
            tensor = torch.from_numpy(np.stack([pixels for _, pixels in batch]))
            predictions = self.infer_batch(tensor, payload.get('recognition_mode', 'cnn'))
            for (item, pixels), (ranked, retrieval) in zip(batch, predictions):
                item['candidates'] = self.candidate_records(ranked)
                item['uncertainty'] = assess(ranked, retrieval, pixels, payload.get('rejection_mode', 'standard'))
                item['status'] = 'abstained' if item['uncertainty']['decision'] == 'abstain' else 'experimental_candidates_only'
        return results

    def recognize_page(self, payload):
        image = decode_image(payload)
        if payload.get("recognition_mode", "cnn") not in MODES or payload.get("rejection_mode", "standard") not in ("standard", "strict_shape"):
            raise ValueError("Invalid recognition or rejection mode.")
        if payload.get("bbox_xyxy") is not None:
            raise ValueError("Page recognition accepts the whole image; omit bbox_xyxy.")
        prepared, detected, metadata = page_ocr.segment_page(
            image, payload.get("direction", "auto"), payload.get("polarity", "auto"))
        cleanup = {"applied": False, "reason": "non_paper_profile_or_legacy_model"}
        if self.full_vocabulary and metadata["image_profile"] == "projection_text":
            prepared, cleanup = clean_paper(prepared)
        results = self.infer_regions(prepared, detected[:page_ocr.MAX_CHARACTERS], payload)
        digest = image_digest(image)
        for item in results:
            item["observation"] = self.corrections.observation(digest, item["bbox_xyxy"], item["candidates"], self.model_sha256)
        lines = {}
        for item in results:
            lines.setdefault(item["line_index"], []).append(
                item["candidates"][0]["character"] if item["candidates"] and item.get("status") != "abstained" else "\u25a1")
        truncated = len(detected) > len(results)
        warnings = metadata["warnings"]
        if truncated:
            warnings.append("character_limit_reached")
        if any(not item["candidates"] for item in results):
            warnings.append("some_regions_need_review")
        quality = page_quality(metadata, len(detected), len(results), warnings)
        return {"status": "experimental_automatic_page_candidates", "device": str(self.device),
                "checkpoint_sha256": self.model_sha256, "closed_set_classes": len(self.classes),
                "image_size": list(image.size), "direction": metadata["direction"],
                "input_polarity": metadata["input_polarity"], "detected_count": len(detected),
                "input_cleanup": cleanup,
                "image_profile": metadata["image_profile"],
                "segmentation_quality": metadata["segmentation_quality"],
                "recognition_quality": quality,
                "processed_count": len(results), "character_limit": page_ocr.MAX_CHARACTERS,
                "abstained_count": sum(item.get("status") == "abstained" for item in results),
                "truncated": truncated, "warnings": warnings, "characters": results,
                "text": "\n".join("".join(chars) for chars in lines.values()),
                "requires_manual_verification": True, "score_is_calibrated_confidence": False,
                "unknown_character_rejection_supported": False, "word_sequence_model_trained": False}


def page_quality(metadata, detected_count, processed_count, warnings):
    """Report segmentation quality signals, never an OCR accuracy claim."""
    profile = metadata.get("image_profile", "no_text")
    geometric = float(metadata.get("segmentation_quality", 0.0) or 0.0)
    flags = []
    if profile == "no_text" or not detected_count:
        flags.append("no_text_detected")
    if "touching_glyphs_split_heuristically" in warnings:
        flags.append("touching_glyphs_split_heuristically")
    if "low_contrast_object_text_segmentation" in warnings:
        flags.append("low_contrast_object_text_segmentation")
    if "bright_incisions_segmented_heuristically" in warnings:
        flags.append("bright_incisions_segmented_heuristically")
    if "shallow_incisions_segmented_heuristically" in warnings:
        flags.append("shallow_incisions_segmented_heuristically")
    if "dense_rubbing_segmented_heuristically" in warnings:
        flags.append("dense_rubbing_segmented_heuristically")
    if "some_glyphs_touch_image_edge" in warnings:
        flags.append("some_glyphs_touch_image_edge")
    if processed_count < detected_count:
        flags.append("character_limit_reached")
    if "some_regions_need_review" in warnings:
        flags.append("some_regions_need_review")
    if not flags and geometric >= .78:
        level = "good"
        recommendation = "字框形状较规则；仍需逐字核对候选和出处。"
    elif profile == "no_text" or not detected_count:
        level = "none"
        recommendation = "请使用字形更清晰、字间距更明显的图片重试。"
    else:
        level = "review"
        recommendation = "请先核对编号框是否完整，再查看每个字的前三候选。"
        if profile == "dense_rubbing_text":
            recommendation = "请对照原图核对小字框与残字；笔画不清时请补拍局部高清照片。"
    return {"level": level, "geometric_score": round(max(0.0, min(1.0, geometric)), 4),
            "flags": flags, "recommendation": recommendation,
            "is_ocr_accuracy": False}


def handler_for(recognizer, public_origins=(), proxy_token=None):
    access = RequestPolicy(public_origins)
    store = get_store()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def reply(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def local_request(self):
            error = access.check(self.headers, self.server.server_port,
                                 proxy_token, self.client_address[0])
            if error:
                self.reply(403, {"error": error})
                return False
            return True

        def do_GET(self):
            if not self.local_request():
                return
            route = urlsplit(self.path)
            if route.path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if route.path in {"/", "/app", "/study", "/review"}:
                try:
                    pages = {'/study': 'study.html', '/review': 'review.html'}
                    data = (p.HERE / 'web' / pages[route.path] if route.path in pages else APP_FILE).read_bytes()
                except OSError:
                    self.reply(503, {"error": "Web app is unavailable."})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)
            elif route.path in STATIC_ASSETS:
                asset, content_type = STATIC_ASSETS[route.path]
                try:
                    data = asset.read_bytes()
                except OSError:
                    self.reply(503, {"error": "Static asset is unavailable."})
                    return
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)
            elif route.path == "/health":
                self.reply(200, dict(recognizer.health(), cloud_services=store.status()))
            elif route.path == "/assistant/status":
                self.reply(200, recognizer.assistant.status())
            elif route.path == "/classes":
                self.reply(200, {"classes": recognizer.classes})
            elif route.path == "/corrections":
                try:
                    records = recognizer.corrections.listing()
                except (OSError, sqlite3.Error):
                    self.reply(503, {"error": "纠错记录暂时无法读取，请检查数据目录权限或磁盘空间后重试。"})
                    return
                self.reply(200, {"records": records, "automatic_training": False})
            elif route.path in {"/corrections/image", "/corrections/export"}:
                try:
                    params = parse_qs(route.query)
                    data = (recognizer.corrections.export() if route.path.endswith("export")
                            else recognizer.corrections.image(params.get("id", [""])[0]))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip" if route.path.endswith("export") else "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    if route.path.endswith("export"):
                        self.send_header("Content-Disposition", 'attachment; filename="reviewed-evidence.zip"')
                    self.end_headers()
                    self.wfile.write(data)
                except ValueError as exc:
                    self.reply(400, {"error": str(exc)})
                except (OSError, sqlite3.Error):
                    self.reply(503, {"error": "纠错证据暂时无法读取，请检查数据目录权限或磁盘空间后重试。"})
            elif route.path == "/search":
                params = parse_qs(route.query, keep_blank_values=True)
                query = params.get("q", [])
                if len(query) != 1:
                    self.reply(400, {"error": "Provide exactly one q search parameter."})
                    return
                try:
                    offsets = params.get("offset", ["0"])
                    if len(offsets) != 1 or not offsets[0].isascii() or not offsets[0].isdecimal() or len(offsets[0]) > 9:
                        raise ValueError("offset must be a nonnegative integer.")
                    kinds = params.get("kind", ["all"])
                    if len(kinds) != 1:
                        raise ValueError("Provide exactly one kind search parameter.")
                    started = time.monotonic()
                    result = recognizer.search(query[0], int(offsets[0]), kinds[0])
                    store.record_query_async("web", "/search", query[0],
                                             latency_ms=int((time.monotonic() - started) * 1000))
                    self.reply(200, result)
                except ValueError as exc:
                    self.reply(400, {"error": str(exc)})
            else:
                self.reply(404, {"error": "Unknown endpoint."})

        def do_POST(self):
            if not self.local_request():
                return
            if self.path not in {"/recognize", "/recognize-page", "/recognize-regions", "/study/ask", "/assistant/ask", "/assistant/study", "/assistant/review", "/assistant/page", "/assistant/learn", "/corrections", "/corrections/review"}:
                self.reply(404, {"error": "Unknown endpoint."})
                return
            if self.headers.get("Transfer-Encoding"):
                self.reply(400, {"error": "Transfer-Encoding is unsupported."})
                return
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                self.reply(415, {"error": "Use application/json."})
                return
            try:
                started = time.monotonic()
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    self.reply(413, {"error": "JSON body must be between 1 byte and 8 MiB."})
                    return
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("Incomplete body.")
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object.")
                serialized_payload = json.dumps(payload, sort_keys=True, ensure_ascii=False)
                cache_key = ""
                if self.path in CACHEABLE_POST_ROUTES:
                    cache_material = "\x00".join((CACHE_KEY_VERSION, recognizer.model_sha256,
                                                  str(recognizer.device),
                                                  self.path, serialized_payload))
                    cache_key = store._digest(cache_material)
                if cache_key:
                    hit = store.cache_get(cache_key)
                    if hit is not None:
                        store.record_query_async("web", self.path, serialized_payload,
                                                 result_hash=store._digest(json.dumps(hit, sort_keys=True, ensure_ascii=False)),
                                                 latency_ms=int((time.monotonic() - started) * 1000), cache_hit=True)
                        self.reply(200, hit)
                        return
                if self.path == "/study/ask":
                    result = recognizer.qa.ask(payload)
                elif self.path == "/assistant/ask":
                    result = recognizer.assistant.ask(payload)
                elif self.path == "/assistant/study":
                    result = recognizer.assistant.study(payload)
                elif self.path == "/assistant/review":
                    result = recognizer.assistant.review(payload)
                elif self.path == "/assistant/page":
                    if payload.get('consent_cloud_images') is True and payload.get('bbox_xyxy') is not None:
                        raise ValueError('图片辅助需提交整张识字原图，不能另行裁切。')
                    source = decode_image(payload) if payload.get('consent_cloud_images') is True else None
                    result = recognizer.assistant.page(payload, source)
                elif self.path == "/assistant/learn":
                    result = recognizer.assistant.learn(payload)
                elif self.path == "/corrections":
                    if payload.get("bbox_xyxy") is not None:
                        raise ValueError("Submit the full original image, not a crop.")
                    result = recognizer.corrections.create(payload, decode_image(payload), recognizer.dictionary)
                elif self.path == "/corrections/review":
                    result = recognizer.corrections.review(payload)
                elif self.path == '/recognize-regions':
                    result = recognizer.recognize_regions(payload)
                else:
                    result = (recognizer.recognize_page(payload) if self.path == "/recognize-page"
                              else recognizer.recognize(payload))
            except (ConfigurationError, ServiceError) as exc:
                self.reply(503, {"error": str(exc), "status": "cloud_unavailable"})
                return
            except (ValueError, UnicodeError) as exc:
                self.reply(400, {"error": str(exc), "status": "not_recognized"})
                return
            except RuntimeError as exc:
                self.log_error('Local inference failed: %s', exc)
                self.reply(503, {"error": "识字服务暂时不可用，请点击“重新识别”重试；如仍失败，请重启识字服务。",
                                 "status": "inference_unavailable"})
                return
            except (OSError, sqlite3.Error):
                self.reply(503, {"error": "Files unavailable; check server permissions and disk space."})
                return
            if cache_key:
                store.cache_set(cache_key, result)
            store.record_query_async("web", self.path, serialized_payload,
                                     result_hash=store._digest(json.dumps(result, sort_keys=True, ensure_ascii=False)),
                                     latency_ms=int((time.monotonic() - started) * 1000), cache_hit=False)
            self.reply(200, result)

        def setup(self):
            super().setup()
            self.connection.settimeout(90)

        def handle(self):
            try:
                super().handle()
            except (ConnectionError, TimeoutError):
                # Refreshing, stopping or closing the page can cancel the socket.
                self.close_connection = True

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    parser.add_argument("--port", type=int, default=8778)
    parser.add_argument("--host", choices=("127.0.0.1", "0.0.0.0"), default="127.0.0.1",
                        help="Use 0.0.0.0 only behind the authenticated HTTPS reverse proxy.")
    parser.add_argument("--public-origin", action="append", default=[],
                        help="Exact trusted HTTPS origin; repeat to allow multiple site addresses.")
    parser.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    parser.add_argument("--retrieval-bank", type=Path,
                        help="Explicit checkpoint-matched font template bank; mismatch is an error.")
    parser.add_argument("--dictionary-supplement", type=Path, default=DEFAULT_SUPPLEMENT if DEFAULT_SUPPLEMENT.exists() else None)
    parser.add_argument("--base-dictionary-only", action="store_true")
    parser.add_argument("--sourced-lexicon", type=Path,
                        help="Verified lookup-only lexical delta (separate from PDF supplements).")
    parser.add_argument("--vocabulary-root", type=Path)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port.")
    try:
        access = RequestPolicy(args.public_origin)
    except ValueError as exc:
        parser.error(str(exc))
    if args.host != "127.0.0.1" and not access.origins:
        parser.error("External binding requires --public-origin and an authenticated HTTPS proxy.")
    proxy_token = os.environ.get("XIAZI_PROXY_TOKEN", "")
    if args.host != "127.0.0.1" and len(proxy_token) < 32:
        parser.error("External binding requires XIAZI_PROXY_TOKEN with at least 32 characters.")
    recognizer = Recognizer(args.device, args.checkpoint, args.dictionary_supplement,
                            args.vocabulary_root, args.base_dictionary_only,
                            sourced_lexicon_path=args.sourced_lexicon,
                            retrieval_bank_path=args.retrieval_bank)
    server = ThreadingHTTPServer((args.host, args.port),
                                 handler_for(recognizer, access.origins, proxy_token))
    p.emit(dict(recognizer.health(), url=(sorted(access.origins)[0] if access.origins
                                        else f"http://127.0.0.1:{server.server_port}")))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        get_store().close()


if __name__ == "__main__":
    main()
