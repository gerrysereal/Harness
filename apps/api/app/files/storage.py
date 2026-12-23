import asyncio
import os
import subprocess
import sys
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from app.config import get_settings

IMAGE_EXTENSIONS: frozenset[str] = frozenset({"png", "jpg", "jpeg", "webp", "gif"})

IMAGE_MIME_BY_EXT: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        "txt",
        "md",
        "csv",
        "pdf",
        "docx",
        "py",
        "ts",
        "tsx",
        "js",
        "jsx",
        "json",
        "yaml",
        "yml",
        "sql",
        "html",
        "css",
        "go",
        "rs",
        "java",
        "c",
        "cpp",
        "h",
        "sh",
        "toml",
        "xml",
        *IMAGE_EXTENSIONS,
    }
)


def is_image_extension(ext: str) -> bool:
    return ext.lower().lstrip(".") in IMAGE_EXTENSIONS


def validate_image_magic(path: Path, ext: str) -> None:
    """Verify actual file header magic bytes match an allowed image format."""
    with path.open("rb") as f:
        head = f.read(16)
    e = ext.lower().lstrip(".")
    valid = (
        (e == "png" and head.startswith(b"\x89PNG\r\n\x1a\n"))
        or (e in ("jpg", "jpeg") and head.startswith(b"\xff\xd8\xff"))
        or (e == "gif" and (head.startswith(b"GIF87a") or head.startswith(b"GIF89a")))
        or (e == "webp" and len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is invalid or corrupted",
        )


def sanitize_extension(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    if not ext or ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '.{ext or 'none'}'",
        )
    return ext


def safe_original_name(filename: str) -> str:
    base = Path(filename).name.strip()
    return (base or "untitled")[:240]


def resolve_user_storage_path(rel_path: str) -> Path:
    root = Path(get_settings().upload_dir).resolve()
    full = (root / rel_path).resolve()
    if root not in full.parents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid storage path")
    return full


async def save_upload(user_id: uuid.UUID, upload: UploadFile) -> tuple[str, Path, str, int]:
    settings = get_settings()
    ext = sanitize_extension(upload.filename or "")
    rel_path = f"{user_id}/{uuid.uuid4().hex}.{ext}"
    root = Path(settings.upload_dir).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid storage path")
    target.parent.mkdir(parents=True, exist_ok=True)

    written = 0
    try:
        with target.open("wb") as out:
            while True:
                chunk = await upload.read(65536)
                if not chunk:
                    break
                written += len(chunk)
                if written > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail="File exceeds maximum allowed size",
                    )
                out.write(chunk)
    except Exception:
        if target.exists():
            target.unlink(missing_ok=True)
        raise
    return rel_path, target, ext, written


def _run_extract_subprocess(path: Path, ext: str, timeout_sec: float) -> str:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.files.extract_worker", str(path), ext],
            capture_output=True,
            timeout=timeout_sec,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="File text extraction timed out",
        ) from exc
    if proc.returncode != 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Failed to extract text from file",
        )
    return proc.stdout.decode("utf-8", errors="replace")


async def extract_text_isolated(path: Path, ext: str) -> str:
    timeout = get_settings().extract_timeout_sec
    return await asyncio.to_thread(_run_extract_subprocess, path, ext, timeout)
