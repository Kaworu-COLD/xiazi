"""Experimental template reranking and conservative, uncalibrated abstention."""

import json
from pathlib import Path
from zipfile import BadZipFile
import numpy as np
import torch
import torch.nn.functional as F

import pipeline as p

BANK = p.ARTIFACTS / "retrieval_v1/templates.npz"
SCAN_BANK = p.ARTIFACTS / "retrieval_guarded_v1/scan_templates.npz"
SMALL_GLYPH_BANK = p.ARTIFACTS / "retrieval_small_glyph_v1/font_templates.npz"
MODES = ("cnn", "hybrid", "adaptive")
ADAPTIVE_POLICY = "scan_train_retrieval_below_095_v1"
SMALL_GLYPH_POLICY = "font_resolutions_20_28_40_below_095_v1"
SMALL_GLYPH_RESOLUTIONS = (20, 28, 40)


def scan_record_identities(manifest):
    fields = ("sample_id", "unicode", "class_index", "source_page", "source_group_id",
              "clean_image_sha256")
    return [{key: row[key] for key in fields} for row in manifest["records"] if row["split"] == "train"]


def shape_features(tensor):
    """Pool each grayscale image independently, including NumPy singleton views.

    NumPy's ``batch[:, None]`` can give the channel dimension a zero stride.
    PyTorch considers that contiguous, but some CUDA adaptive pooling kernels
    then reuse the first image. Reinsert the channel dimension in torch so its
    stride is nonzero; contiguous() alone does not fix this layout.
    """
    if tensor.ndim != 4 or tensor.shape[1] != 1:
        raise ValueError("Shape retrieval requires a batch of grayscale images.")
    safe = tensor.squeeze(1).unsqueeze(1).contiguous()
    return F.normalize(F.adaptive_avg_pool2d(safe, (32, 32)).flatten(1), dim=1)


class TemplateFusion:
    def __init__(self, recognizer, bank_path=None):
        self.templates = None
        self.shapes = None
        self.bank_path = Path(bank_path).resolve() if bank_path is not None else BANK
        self.metadata = None
        self.scan_features = None
        self.scan_labels = None
        self.scan_metadata = None
        self.small_glyph_features = None
        self.small_glyph_metadata = None
        self.small_glyph_unavailable_reason = "template_bank_unavailable"
        self.adaptive_unavailable_reason = "template_bank_unavailable"
        explicit = bank_path is not None
        if explicit and (not recognizer.full_vocabulary or not self.bank_path.is_file()):
            raise ValueError("The requested template bank is missing or the model is unsupported.")
        if not recognizer.full_vocabulary or not self.bank_path.is_file():
            return
        with np.load(self.bank_path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata"].item()))
            if metadata["checkpoint_sha256"] != recognizer.model_sha256:
                if explicit:
                    raise ValueError("The requested template bank belongs to a different checkpoint.")
                return
            vectors = data["features"].astype("float32")
            shapes = data["shapes"].astype("float32")
        if (metadata["checkpoint_sha256"] != recognizer.model_sha256
                or metadata["classes_sha256"] != p.digest(recognizer.vocabulary_root / "classes.json")
                or metadata["font_sha256"] != p.digest(p.ARTIFACTS / "font/NotoSerifTangut-Regular.ttf")
                or vectors.shape != (len(recognizer.classes), 512)
                or not np.isfinite(vectors).all()
                or shapes.shape != (len(recognizer.classes), 3, 1024)
                or not np.isfinite(shapes).all()
                or not np.allclose(np.linalg.norm(shapes, axis=2), 1, atol=1e-4)
                or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4)):
            raise ValueError("Template bank does not match the frozen model, font or vocabulary.")
        self.templates = torch.from_numpy(vectors).to(recognizer.device)
        self.shapes = torch.from_numpy(shapes).to(recognizer.device)
        self.metadata = metadata
        self.load_scan_bank(recognizer)
        self.load_small_glyph_bank(recognizer)

    def load_small_glyph_bank(self, recognizer, path=None):
        """Optional synthetic companion; incompatible files fall back to scan retrieval.

        These are fixed-resolution views of the training font, with known class
        identities. No photographed or held-out scan glyph belongs in this bank.
        """
        explicit = path is not None
        path = Path(path) if explicit else SMALL_GLYPH_BANK
        self.small_glyph_features = self.small_glyph_metadata = None
        self.small_glyph_unavailable_reason = "small_glyph_bank_missing"
        if not path.is_file():
            if explicit:
                raise ValueError("Incompatible small glyph bank: missing file.")
            return
        try:
            with path.open("rb") as stream, np.load(stream, allow_pickle=False) as data:
                metadata = json.loads(str(data["metadata"].item()))
                features, labels = data["features"], data["labels"]
            if not isinstance(metadata, dict):
                raise ValueError("Incompatible small glyph bank metadata.")
            count = len(recognizer.classes)
            if (self.templates is None
                    or metadata.get("schema") != "xiazi-low-resolution-font-retrieval-v1"
                    or metadata.get("policy") != SMALL_GLYPH_POLICY
                    or metadata.get("resolutions") != list(SMALL_GLYPH_RESOLUTIONS)
                    or metadata.get("checkpoint_sha256") != recognizer.model_sha256
                    or metadata.get("classes_sha256") != p.digest(recognizer.vocabulary_root / "classes.json")
                    or metadata.get("dataset_sha256") != p.digest(recognizer.vocabulary_root / "dataset.json")
                    or metadata.get("font_sha256") != p.digest(p.ARTIFACTS / "font/NotoSerifTangut-Regular.ttf")
                    or metadata.get("font_bank_sha256") != p.digest(self.bank_path)
                    or metadata.get("source_kind") != "training_font_synthetic_only"
                    or metadata.get("contains_development_or_audit") is not False
                    or metadata.get("contains_real_photos") is not False
                    or features.dtype != np.dtype("float32")
                    or features.shape != (len(SMALL_GLYPH_RESOLUTIONS) * count, 512)
                    or not np.isfinite(features).all()
                    or not np.allclose(np.linalg.norm(features, axis=1), 1, atol=1e-4)
                    or labels.dtype != np.dtype("int64")
                    or not np.array_equal(labels, np.tile(np.arange(count), len(SMALL_GLYPH_RESOLUTIONS)))):
                raise ValueError("Incompatible small glyph bank.")
            # Class order is verified above; retain the view dimension explicitly.
            self.small_glyph_features = torch.from_numpy(features).to(recognizer.device)
            self.small_glyph_metadata = metadata
            self.small_glyph_unavailable_reason = None
        except (OSError, BadZipFile, KeyError, ValueError, IndexError, TypeError):
            self.small_glyph_unavailable_reason = "small_glyph_bank_identity_or_contents_mismatch"
            if explicit:
                raise ValueError("Incompatible small glyph bank.")

    def load_scan_bank(self, recognizer, path=None):
        """Only the frozen scan TRAIN partition may augment font templates."""
        explicit = path is not None
        path = Path(path) if path is not None else SCAN_BANK
        self.scan_features = self.scan_labels = self.scan_metadata = None
        manifest_path = recognizer.vocabulary_root / "scans/manifest.json"
        self.adaptive_unavailable_reason = "scan_bank_or_manifest_missing"
        if not path.is_file() or not manifest_path.is_file():
            return
        try:
            manifest = p.read_json(manifest_path)
            records = scan_record_identities(manifest)
            with np.load(path, allow_pickle=False) as data:
                metadata = json.loads(str(data["metadata"].item()))
                features = data["features"].astype("float32")
                labels = data["labels"]
            held_out = [row for row in manifest["records"] if row["split"] != "train"]
            if (metadata.get("schema") != "xiazi-guarded-scan-retrieval-v1"
                    or metadata.get("policy") != ADAPTIVE_POLICY
                    or metadata.get("checkpoint_sha256") != recognizer.model_sha256
                    or metadata.get("classes_sha256") != p.digest(recognizer.vocabulary_root / "classes.json")
                    or metadata.get("font_bank_sha256") != p.digest(self.bank_path)
                    or metadata.get("scan_manifest_sha256") != p.digest(manifest_path)
                    or metadata.get("records") != records
                    or metadata.get("contains_development_or_audit") is not False
                    or not records or len({row["sample_id"] for row in records}) != len(records)
                    or {row["source_group_id"] for row in records} & {row["source_group_id"] for row in held_out}
                    or {row["source_page"] for row in records} & {row["source_page"] for row in held_out}
                    or labels.dtype != np.dtype("int64")
                    or not np.array_equal(labels, [row["class_index"] for row in records])
                    or not np.all((labels >= 0) & (labels < len(recognizer.classes)))
                    or any(recognizer.classes[row["class_index"]]["unicode"] != row["unicode"] for row in records)
                    or features.shape != (len(records), 512) or not np.isfinite(features).all()
                    or not np.allclose(np.linalg.norm(features, axis=1), 1, atol=1e-4)):
                raise ValueError("Incompatible scan retrieval bank.")
            self.scan_features = torch.from_numpy(features).to(recognizer.device)
            self.scan_labels = torch.from_numpy(labels).to(recognizer.device)
            self.scan_metadata = metadata
            self.adaptive_unavailable_reason = None
        except (OSError, KeyError, ValueError, IndexError, TypeError):
            # A missing or stale companion must not break the baseline or legacy models.
            self.adaptive_unavailable_reason = "scan_bank_identity_or_contents_mismatch"
            if explicit:
                raise ValueError("Incompatible scan retrieval bank.")

    def infer(self, model, tensor, mode="cnn"):
        if mode not in MODES:
            raise ValueError("recognition_mode must be cnn, hybrid or adaptive.")
        if mode == "hybrid" and self.templates is None:
            raise ValueError("Template fusion is unavailable for this checkpoint.")
        if mode == "adaptive" and self.scan_features is None:
            raise ValueError("Adaptive retrieval is unavailable for this checkpoint.")
        features = model[:-1](tensor)
        probabilities = model[-1](features).softmax(1)
        scores, indices = probabilities.topk(3, dim=1)
        similarities = None
        shape_similarities = None
        adaptive_similarities = None
        if self.templates is not None:
            similarities = F.normalize(features, dim=1) @ self.templates.T
            shape_similarities = (shape_features(tensor)
                                  @ self.shapes.flatten(0, 1).T).reshape(len(tensor), -1, 3).amax(2)
        if mode == "adaptive":
            adaptive_similarities = similarities.clone()
            raw = F.normalize(features, dim=1) @ self.scan_features.T
            adaptive_similarities.scatter_reduce_(1, self.scan_labels.expand(len(tensor), -1), raw,
                                                  reduce="amax", include_self=True)
            scan_nearest = adaptive_similarities.argmax(1)
            if self.small_glyph_features is not None:
                small_matches = (F.normalize(features, dim=1) @ self.small_glyph_features.T).reshape(
                    len(tensor), len(SMALL_GLYPH_RESOLUTIONS), -1).amax(1)
                adaptive_similarities = torch.maximum(adaptive_similarities, small_matches)
            near_scores, near_ids = adaptive_similarities.topk(2, dim=1)
        output = []
        for row in range(len(tensor)):
            ids, values = indices[row], scores[row]
            nearest = int(similarities[row].argmax()) if similarities is not None else None
            baseline_ids = ids.tolist()
            if mode == "hybrid":
                # Keep the baseline top-three set; fusion only changes its ordering.
                fused = .8 * values + .2 * (similarities[row, ids] + 1) / 2
                order = fused.argsort(descending=True, stable=True)
                ids, values = ids[order], values[order]
            if mode == "adaptive":
                retrieved = int(near_ids[row, 0])
                if float(scores[row, 0]) < .95 and float(near_scores[row, 0] - near_scores[row, 1]) >= 0:
                    sequence = list(dict.fromkeys([retrieved] + baseline_ids))[:3]
                    ids = torch.tensor(sequence, device=tensor.device)
                    # A retrieved class keeps its OWN raw probability, even if tiny.
                    values = probabilities[row, ids]
            pairs = list(zip(ids.tolist(), values.tolist()))
            sim = float(similarities[row, ids[0]]) if similarities is not None else None
            output.append((pairs, {"mode": mode, "template_similarity": sim,
                                   "template_agrees": nearest == int(ids[0]) if nearest is not None else None,
                                   "shape_similarity": float(shape_similarities[row, ids[0]]) if shape_similarities is not None else None,
                                   "bank_available": self.templates is not None,
                                   "baseline_top3_preserved": set(ids.tolist()) == set(baseline_ids),
                                   **({"policy": ADAPTIVE_POLICY,
                                       "baseline_top1": baseline_ids[0],
                                       "baseline_agrees": int(ids[0]) == baseline_ids[0],
                                       "ranking_changed": ids.tolist() != baseline_ids,
                                       "retrieval_agrees": int(ids[0]) == retrieved,
                                       "retrieval_similarity": float(adaptive_similarities[row, ids[0]]),
                                       "small_glyph_bank_available": self.small_glyph_features is not None,
                                       "small_glyph_policy": SMALL_GLYPH_POLICY if self.small_glyph_features is not None else None,
                                       "small_glyph_changed_retrieval": retrieved != int(scan_nearest[row]),
                                       "scan_bank_available": True} if mode == "adaptive" else {})}))
        return output


def assess(pairs, retrieval, pixels, rejection_mode="standard"):
    if rejection_mode not in ("standard", "strict_shape"):
        raise ValueError("rejection_mode must be standard or strict_shape.")
    values = sorted((score for _, score in pairs), reverse=True)
    flags = []
    ink = np.asarray(pixels)[0] > .3
    fraction = float(ink.mean())
    if fraction < .012 or fraction > .65:
        flags.append("abnormal_ink_density")
    if values[0] < .65:
        flags.append("low_model_score")
    if len(values) > 1 and values[0] - values[1] < .18:
        flags.append("ambiguous_candidates")
    if retrieval["template_similarity"] is not None and retrieval["template_similarity"] < .65:
        flags.append("weak_template_match")
    if retrieval["template_agrees"] is False:
        flags.append("model_template_disagreement")
    if retrieval.get("baseline_agrees") is False:
        flags.append("model_retrieval_disagreement")
    shape_warnings = []
    if retrieval.get("shape_similarity") is not None and retrieval["shape_similarity"] < .80:
        shape_warnings.append("weak_direct_shape_match")
        if rejection_mode == "strict_shape":
            flags.append("weak_direct_shape_match")
    # Reranking must not accept a runner-up on the strength of the old winner's score.
    if pairs[0][1] < .65:
        flags.append("selected_candidate_low_score")
    return {"decision": "abstain" if flags else "candidate", "flags": flags,
            "shape_warnings": shape_warnings, "rejection_mode": rejection_mode,
            "policy": "heuristic_v1_not_calibrated", "validated_unknown_rejection": False,
            "note_zh": "暂不确定，请核对原图与出处。" if flags else "候选仍需人工核对。",
            "retrieval": retrieval}
