"""Secure photo evidence storage with magic-byte validation, UUID filenames, and SHA-256 integrity hashing."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

from werkzeug.datastructures import FileStorage

ALLOWED_FORMATS: dict[str, tuple[str, str]] = {
    "jpeg": ("image/jpeg", ".jpg"),
    "png": ("image/png", ".png"),
    "webp": ("image/webp", ".webp"),
}


def detect_image_type(data: bytes) -> str | None:
    """Verify real binary image signature (magic bytes) so renamed scripts/executables are rejected."""
    if len(data) < 12:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _sanitize_original_name(name: str) -> str:
    base = Path(name or "evidence").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return (cleaned or "evidence")[:120]


def validate_and_store_image(
    file_obj: FileStorage,
    upload_dir: Path,
    *,
    max_bytes: int,
) -> dict[str, Any]:
    """Read, validate signature & size, hash (SHA-256), and persist image under a random UUID filename."""
    data = file_obj.read(max_bytes + 1)
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"Image exceeds max size of {max_bytes // (1024 * 1024)} MB.")

    fmt = detect_image_type(data)
    if not fmt:
        raise ValueError("Invalid image format. Only genuine JPEG, PNG, or WEBP photos are accepted.")

    mime_type, ext = ALLOWED_FORMATS[fmt]
    stored_filename = f"{uuid.uuid4().hex}{ext}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = (upload_dir / stored_filename).resolve()
    if target.parent != upload_dir.resolve():
        raise ValueError("Unsafe storage path rejected.")

    target.write_bytes(data)
    sha256_hash = hashlib.sha256(data).hexdigest()

    return {
        "stored_filename": stored_filename,
        "original_name": _sanitize_original_name(file_obj.filename or f"photo{ext}"),
        "mime_type": mime_type,
        "byte_size": len(data),
        "sha256_hash": sha256_hash,
    }


def safe_resolve_evidence_path(upload_dir: Path, stored_filename: str) -> Path | None:
    """Resolve stored evidence file strictly inside upload_dir (blocks any path traversal)."""
    if not re.match(r"^[0-9a-f]{32}\.(jpg|png|webp)$", stored_filename or ""):
        return None
    root = upload_dir.resolve()
    candidate = (root / stored_filename).resolve()
    if candidate.parent != root or not candidate.is_file():
        return None
    return candidate


def delete_evidence_files(upload_dir: Path, stored_filenames: list[str]) -> None:
    for name in stored_filenames:
        p = safe_resolve_evidence_path(upload_dir, name)
        if p:
            try:
                p.unlink()
            except OSError:
                pass
