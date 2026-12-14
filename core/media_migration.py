"""Safe manifest and copy helpers for local Django media during DB migration."""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath


class MediaMigrationError(RuntimeError):
    """Raised when media cannot be copied without risking data loss."""


def _safe_relative_name(name):
    if not isinstance(name, str) or not name.strip():
        raise MediaMigrationError("Media reference is empty or invalid.")
    normalized = name.replace("\\", "/")
    relative = PurePosixPath(normalized)
    if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
        raise MediaMigrationError(f"Unsafe media path: {name!r}")
    if relative.parts and ":" in relative.parts[0]:
        raise MediaMigrationError(f"Unsafe media path: {name!r}")
    return Path(*relative.parts)


def _inside(root, candidate):
    try:
        candidate.relative_to(root)
        return True
    except ValueError:
        return False


def _digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def build_media_manifest(references, source_root):
    root = Path(source_root).expanduser().resolve()
    if not root.is_dir():
        raise MediaMigrationError(f"Source media directory does not exist: {root}")
    manifest = {}
    for name in sorted({item for item in references if item}):
        relative = _safe_relative_name(name)
        source = (root / relative).resolve()
        if not _inside(root, source) or not source.is_file():
            raise MediaMigrationError(
                f"Referenced media is missing or outside MEDIA_ROOT: {name}"
            )
        manifest[relative.as_posix()] = {
            "size": source.stat().st_size,
            "sha256": _digest(source),
        }
    return manifest


def copy_media_manifest(source_root, target_root, manifest, apply=False):
    source = Path(source_root).expanduser().resolve()
    target = Path(target_root).expanduser().resolve()
    if source == target:
        raise MediaMigrationError("Source and target media directories must differ.")
    if not target.exists() and not apply:
        target_state = "will_be_created"
    else:
        target.mkdir(parents=True, exist_ok=True) if apply else None
        if target.exists() and not target.is_dir():
            raise MediaMigrationError(f"Target media path is not a directory: {target}")
        target_state = "existing"
    copied = []
    unchanged = []
    for name, metadata in sorted(manifest.items()):
        relative = _safe_relative_name(name)
        source_file = (source / relative).resolve()
        target_file = (target / relative).resolve()
        if not _inside(source, source_file) or not source_file.is_file():
            raise MediaMigrationError(f"Source media changed or disappeared: {name}")
        if not _inside(target, target_file):
            raise MediaMigrationError(f"Target media path escapes MEDIA_ROOT: {name}")
        actual_hash = _digest(source_file)
        if actual_hash != metadata["sha256"] or source_file.stat().st_size != metadata["size"]:
            raise MediaMigrationError(f"Source media changed after preflight: {name}")
        if target_file.exists():
            if not target_file.is_file() or _digest(target_file) != actual_hash:
                raise MediaMigrationError(
                    f"Target media collision; refusing to overwrite: {name}"
                )
            unchanged.append(name)
            continue
        copied.append(name)
        if not apply:
            continue
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=str(target_file.parent), prefix=".kramo-media-", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            with source_file.open("rb") as source_stream:
                shutil.copyfileobj(source_stream, temporary)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            if _digest(temporary_path) != actual_hash:
                raise MediaMigrationError(f"Copied media hash mismatch: {name}")
            # Atomic create: do not replace a file that appeared after preflight.
            try:
                os.link(temporary_path, target_file)
            except FileExistsError:
                if not target_file.is_file() or _digest(target_file) != actual_hash:
                    raise MediaMigrationError(
                        f"Target media collision during copy: {name}"
                    )
                unchanged.append(name)
                copied.remove(name)
        finally:
            temporary_path.unlink(missing_ok=True)
    return {
        "source_root": str(source),
        "target_root": str(target),
        "mode": "applied" if apply else "dry-run",
        "files_to_copy": copied,
        "already_identical": unchanged,
        "file_count": len(manifest),
        "total_bytes": sum(item["size"] for item in manifest.values()),
        "target_state": target_state,
    }
