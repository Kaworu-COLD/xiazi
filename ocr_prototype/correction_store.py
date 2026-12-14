"""Explicit-consent image evidence and append-only human review history."""

import hashlib
import hmac
import io
import json
import secrets
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


def user_directory():
    return (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent.parent / "work") / "user_data"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def image_digest(image):
    return hashlib.sha256(str(image.size).encode() + image.convert("RGB").tobytes()).hexdigest()


class CorrectionStore:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else user_directory()
        self.key = secrets.token_bytes(32)

    def observation(self, digest, box, candidates, checkpoint):
        snapshot = {"image_sha256": digest, "bbox_xyxy": box,
                    "candidates": candidates, "checkpoint_sha256": checkpoint}
        proof = canonical(snapshot)
        return {"snapshot": snapshot, "proof": proof,
                "signature": hmac.new(self.key, proof.encode(), "sha256").hexdigest()}

    def connect(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.directory / "corrections.sqlite3", timeout=10)
        connection.row_factory = sqlite3.Row
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL,
                image BLOB NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL,
                timestamp TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL,
                note TEXT NOT NULL, version INTEGER NOT NULL);
        """)
        return connection

    @staticmethod
    def label_evidence(code, source_id, dictionary):
        if not isinstance(code, str) or code not in dictionary:
            raise ValueError("Choose a corrected Unicode with dictionary evidence.")
        entry = dictionary[code]
        source = next((row for row in entry.get("source_records", []) if row.get("record_id") == source_id), None)
        if not source:
            raise ValueError("Select a source record belonging to the corrected character.")
        return {"unicode": code, "character": entry["character"], "source_record": source}

    def create(self, payload, image, dictionary):
        if payload.get("consent_save_image") is not True:
            raise ValueError("Explicit consent to save image evidence is required.")
        observation = payload.get("observation")
        if not isinstance(observation, dict) or not isinstance(observation.get("snapshot"), dict):
            raise ValueError("A signed recognition observation is required.")
        proof = observation.get("proof")
        if not isinstance(proof, str):
            raise ValueError("A signed observation proof is required.")
        signature = observation.get("signature")
        expected = hmac.new(self.key, proof.encode(), "sha256").hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError("Observation is invalid or expired; recognize the image again.")
        snapshot = json.loads(proof)
        if snapshot != observation["snapshot"]:
            raise ValueError("Observation snapshot does not match its signed proof.")
        if image_digest(image) != snapshot.get("image_sha256"):
            raise ValueError("Source image does not match the recognition evidence.")
        box = snapshot["bbox_xyxy"]
        if (not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box)
                or not (0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height)):
            raise ValueError("Invalid source image coordinates.")
        note = payload.get("note", "")
        if not isinstance(note, str) or not 2 <= len(note.strip()) <= 1000:
            raise ValueError("Provide an evidence note (2 to 1000 characters).")
        label = self.label_evidence(payload.get("corrected_unicode"), payload.get("source_record_id"), dictionary)
        record_id, now = uuid.uuid4().hex, datetime.now(timezone.utc).isoformat()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        data = {"observation": snapshot, "correction": label, "note": note.strip(),
                "stored_png_sha256": hashlib.sha256(buffer.getvalue()).hexdigest(),
                "expert_reviewed": False, "automatically_used_for_training": False}
        connection = self.connect()
        try:
            with connection:
                connection.execute("INSERT INTO records VALUES (?, ?, ?, ?, 'pending', 1)",
                                   (record_id, now, canonical(data), buffer.getvalue()))
                connection.execute("INSERT INTO events(record_id,timestamp,action,actor,note,version) VALUES (?,?,'submitted','local_user',?,1)",
                                   (record_id, now, note.strip()))
        finally:
            connection.close()
        return {"id": record_id, "status": "pending", "version": 1}

    def listing(self, approved_only=False):
        if not (self.directory / "corrections.sqlite3").exists():
            return []
        connection = self.connect()
        try:
            rows = connection.execute("SELECT id,created,payload,status,version FROM records " +
                                      ("WHERE status='approved' " if approved_only else "") + "ORDER BY created DESC").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["payload"] = json.loads(item["payload"])
                item["events"] = [dict(event) for event in connection.execute(
                    "SELECT timestamp,action,actor,note,version FROM events WHERE record_id=? ORDER BY sequence", (row["id"],))]
                result.append(item)
            return result
        finally:
            connection.close()

    def review(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object.")
        status, actor, note = payload.get("status"), payload.get("reviewer"), payload.get("note")
        if status not in {"approved", "rejected", "pending"} or payload.get("evidence_checked") is not True:
            raise ValueError("Explicit evidence check and a valid review status are required.")
        if any(not isinstance(v, str) or not 2 <= len(v.strip()) <= 1000 for v in (actor, note)):
            raise ValueError("Provide reviewer name and an evidence note.")
        version = payload.get("version")
        if type(version) is not int or version < 1:
            raise ValueError("A current record version is required.")
        record_id = payload.get("id")
        if not isinstance(record_id, str) or len(record_id) != 32 or any(c not in "0123456789abcdef" for c in record_id):
            raise ValueError("Invalid record ID.")
        connection = self.connect()
        try:
            with connection:
                changed = connection.execute("UPDATE records SET status=?,version=version+1 WHERE id=? AND version=?",
                                             (status, payload.get("id"), version))
                if changed.rowcount != 1:
                    raise ValueError("Record missing or changed; refresh before reviewing.")
                connection.execute("INSERT INTO events(record_id,timestamp,action,actor,note,version) VALUES (?,?,?,?,?,?)",
                                   (payload["id"], datetime.now(timezone.utc).isoformat(), status, actor.strip(), note.strip(), version + 1))
        finally:
            connection.close()
        return {"id": payload["id"], "status": status, "version": version + 1,
                "expert_reviewed": False, "automatically_used_for_training": False}

    def image(self, record_id):
        if not isinstance(record_id, str) or len(record_id) != 32 or not all(c in "0123456789abcdef" for c in record_id):
            raise ValueError("Invalid record ID.")
        connection = self.connect()
        try:
            row = connection.execute("SELECT image FROM records WHERE id=?", (record_id,)).fetchone()
            if row is None:
                raise ValueError("Record not found.")
            return bytes(row["image"])
        finally:
            connection.close()

    def export(self):
        import zipfile
        output = io.BytesIO()
        records = self.listing(approved_only=True)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for record in records:
                name = "images/" + record["id"] + ".png"
                record["image_file"] = name
                archive.writestr(name, self.image(record["id"]))
            archive.writestr("manifest.json", json.dumps({"schema": "xiazi-reviewed-evidence-v1", "records": records,
                "expert_reviewed": False, "requires_dataset_curator_validation": True,
                "automatic_training": False}, ensure_ascii=False, indent=2))
        return output.getvalue()
