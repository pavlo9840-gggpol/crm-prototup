#!/usr/bin/env python3
"""Build a static stable Windows update feed from a signed Kramo release."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import tempfile
import zipfile

from verify_release import load_signed_manifest, verify_release

CHUNK_SIZE = 1024 * 1024
MAX_RELEASE_BYTES = 2 * 1024 * 1024 * 1024

def sha256_file(path):
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()

def safe_zip_release(root, output):
    root = Path(root).resolve()
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output == root or root in output.parents:
        raise ValueError("package output must be outside the signed release directory")
    files = sorted(root.rglob("*"))
    if any(path.is_symlink() for path in files):
        raise ValueError("release contains a symlink")
    fd, temporary = tempfile.mkstemp(prefix=".kramo-update-", suffix=".zip", dir=output.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
            for path in files:
                if not path.is_file():
                    continue
                relative = path.relative_to(root).as_posix()
                info = zipfile.ZipInfo(relative, date_time=(2020, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                with path.open("rb") as source, archive.open(info, "w") as target:
                    while True:
                        chunk = source.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        target.write(chunk)
        size, digest = sha256_file(temporary)
        if size > MAX_RELEASE_BYTES:
            raise ValueError("compressed package exceeds 2 GiB limit")
        os.replace(temporary, output)
        return size, digest
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--public-key", required=True, help="Publisher Ed25519 public key (PEM or base64url)")
    parser.add_argument("--package-output", required=True, type=Path)
    parser.add_argument("--package-url", required=True)
    parser.add_argument("--feed-output", required=True, type=Path)
    parser.add_argument("--notes", default="")
    args = parser.parse_args()
    parsed_url = urlparse(args.package_url)
    if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username or parsed_url.password:
        parser.error("--package-url must be an absolute HTTPS URL without embedded credentials")
    if len(args.notes) > 4000:
        parser.error("--notes cannot exceed 4000 characters")
    try:
        version = verify_release(args.release, args.public_key)
        _, _, sequence = load_signed_manifest(args.release, args.public_key)
        if sequence < 1:
            raise ValueError("stable feed requires a signed release sequence >= 1")
        release_root = Path(args.release)
        for required in ("app/manage.py", "runtime/python.exe", "desktop/Kramo.Desktop.exe", "update.ps1"):
            if not (release_root / required).is_file():
                raise ValueError("Windows release is missing required file: " + required)
        size, digest = safe_zip_release(args.release, args.package_output)
    except Exception as exc:
        parser.error("release validation/package failed: " + str(exc))
    feed = {
        "channel": "stable",
        "version": version,
        "release_sequence": sequence,
        "package_url": args.package_url,
        "package_sha256": digest,
        "package_size": size,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "notes": args.notes,
    }
    args.feed_output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".kramo-feed-", suffix=".json", dir=args.feed_output.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(feed, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, args.feed_output)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise
    print("Stable feed written:", args.feed_output)
    print("Release:", version, "sequence:", sequence)
    print("Package SHA-256:", digest, "bytes:", size)

if __name__ == "__main__":
    main()