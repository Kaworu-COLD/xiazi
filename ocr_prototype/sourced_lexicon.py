"""Load sourced gloss additions separately from frozen training dictionaries."""
import copy
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from dictionary_quality import definition_key, unresolved_reason


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_sourced_lexicon(base, manifest_path, base_dictionary_path):
    """Return an additive lookup copy; fail closed on provenance/base mismatch."""
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    manifest = _read(manifest_path)
    if (manifest.get("schema") != "xiazi-sourced-lexical-delta-manifest-v1"
            or manifest.get("status") != "runtime_lookup_only"):
        raise ValueError("Unsupported sourced lexical supplement or inactive draft.")
    base_path = Path(base_dictionary_path)
    if (_digest(base_path) != manifest.get("base_dictionary_sha256")
            or base != _read(base_path)):
        raise ValueError("Sourced lexical supplement base dictionary mismatch.")

    files = {}
    for item in manifest.get("files", []):
        relative = item.get("path")
        if not isinstance(relative, str) or not relative or relative in files:
            raise ValueError("Invalid or duplicate sourced lexical file path.")
        path = (root / relative).resolve()
        if (Path(relative).is_absolute() or not path.is_relative_to(root)
                or not path.is_file() or _digest(path) != item.get("sha256")):
            raise ValueError("Sourced lexical file identity mismatch.")
        files[relative] = path

    def evidence_file(relative):
        if not isinstance(relative, str) or relative not in files:
            raise ValueError("Sourced lexical evidence is not in the verified manifest.")
        return files[relative]

    delta = _read(evidence_file(manifest.get("delta_file")))
    if (delta.get("schema") != "xiazi-sourced-lexical-delta-v1"
            or delta.get("status") != "runtime_lookup_only"
            or not delta.get("batch_id") or delta["batch_id"] != manifest.get("batch_id")
            or delta.get("base_dictionary_sha256") != manifest["base_dictionary_sha256"]
            or delta.get("words") != [] or manifest.get("word_entries_added") != 0):
        raise ValueError("Invalid sourced lexical delta identity or scope.")
    for record in (manifest, delta):
        if any(record.get(key) is not False for key in
               ("expert_reviewed", "training_approval_granted", "photo_labels_promoted")):
            raise ValueError("Sourced lexical lookup cannot imply review or training approval.")

    additions = delta.get("characters")
    if (not isinstance(additions, list) or not additions
            or type(manifest.get("head_entries_added")) is not int
            or len(additions) != manifest["head_entries_added"]):
        raise ValueError("Sourced lexical addition count mismatch.")
    codes = {row["unicode"] for row in base["characters"]}
    word_map = {row["record_id"]: row["tangut_text"] for row in base["words"]}
    source_ids = {source["record_id"] for row in base["characters"] + base["words"]
                  for source in row["source_records"]}
    sources_added = 0
    for row in additions:
        char, code = row.get("character"), row.get("unicode")
        if (not isinstance(char, str) or len(char) != 1 or code != f"U+{ord(char):X}"
                or not (0x17000 <= ord(char) <= 0x187FF or 0x18D00 <= ord(char) <= 0x18DFF)
                or code in codes or row.get("reconstructions") != []):
            raise ValueError("Invalid or duplicate sourced lexical character.")
        codes.add(code)
        sources = row.get("source_records") or []
        available = set()
        if not sources:
            raise ValueError("Missing sourced lexical references.")
        for source in sources:
            identity = source.get("record_id")
            url = urlsplit(source.get("source_url", ""))
            if (not identity or identity in source_ids or source.get("source_record_id") != identity
                    or not source.get("source_id") or not source.get("source_title")
                    or not source.get("source_section") or not source.get("rights_status")
                    or url.scheme not in {"http", "https"} or not url.netloc
                    or source.get("review_status") != "source_transcribed_not_expert_reviewed"
                    or any(source.get(key) is not False for key in
                           ("human_reviewed", "expert_reviewed", "training_approval_granted"))):
                raise ValueError("Invalid sourced lexical provenance or review state.")
            evidence = source.get("evidence") or {}
            html = evidence_file(evidence.get("html"))
            excerpt = evidence_file(evidence.get("excerpt"))
            if (_digest(html) != evidence.get("html_sha256") or not excerpt.stat().st_size):
                raise ValueError("Sourced lexical evidence identity mismatch.")
            source_ids.add(identity)
            available.add(identity)
            sources_added += 1
        definitions = row.get("definitions") or []
        if (not definitions or len({definition_key(d) for d in definitions}) != len(definitions)
                or any(unresolved_reason(d) for d in definitions)):
            raise ValueError("Missing, duplicate or unresolved sourced lexical gloss.")
        for definition in definitions:
            references = definition.get("source_record_ids") or [definition.get("source_record_id")]
            if (not isinstance(definition.get("text"), str) or not definition["text"].strip()
                    or definition.get("source_record_id") not in available
                    or not set(references) <= available):
                raise ValueError("Sourced lexical gloss lost its source reference.")
        linked = row.get("word_ids") or []
        if len(linked) != len(set(linked)) or any(char not in word_map.get(key, "") for key in linked):
            raise ValueError("Sourced lexical word reference mismatch.")

    merged = copy.deepcopy(base)
    merged["characters"].extend(copy.deepcopy(additions))
    merged["characters"].sort(key=lambda row: row["unicode"])
    merged["counts"]["unique_characters"] += len(additions)
    merged["counts"]["character_source_records"] += sources_added
    return merged, {
        "batch_id": delta["batch_id"], "status": "loaded_for_lookup_only",
        "head_entries_added": len(additions), "word_entries_added": 0,
        "added_unicodes": [row["unicode"] for row in additions],
        "base_dictionary_sha256": manifest["base_dictionary_sha256"],
        "manifest_sha256": _digest(manifest_path),
        "review_status": "source_transcribed_not_expert_reviewed",
        "expert_reviewed": False, "training_approval_granted": False, "photo_labels_promoted": False,
    }
