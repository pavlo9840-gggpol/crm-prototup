import tempfile
from pathlib import Path
from unittest import TestCase

from core.media_migration import (
    MediaMigrationError,
    build_media_manifest,
    copy_media_manifest,
)


class MediaMigrationTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "old-media"
        self.target = self.root / "new-media"
        (self.source / "products").mkdir(parents=True)
        (self.source / "products" / "photo.bin").write_bytes(b"kramo-media")

    def test_manifest_hashes_referenced_files(self):
        manifest = build_media_manifest(["products/photo.bin"], self.source)
        self.assertEqual(manifest["products/photo.bin"]["size"], 11)
        self.assertEqual(len(manifest["products/photo.bin"]["sha256"]), 64)

    def test_missing_media_blocks_preflight(self):
        with self.assertRaisesRegex(MediaMigrationError, "missing or outside"):
            build_media_manifest(["missing.pdf"], self.source)

    def test_path_traversal_is_rejected(self):
        with self.assertRaisesRegex(MediaMigrationError, "Unsafe media path"):
            build_media_manifest(["../secret.txt"], self.source)

    def test_dry_run_does_not_create_target_or_copy_files(self):
        manifest = build_media_manifest(["products/photo.bin"], self.source)
        report = copy_media_manifest(self.source, self.target, manifest)
        self.assertEqual(report["mode"], "dry-run")
        self.assertFalse(self.target.exists())

    def test_apply_copies_and_verifies_media(self):
        manifest = build_media_manifest(["products/photo.bin"], self.source)
        report = copy_media_manifest(self.source, self.target, manifest, apply=True)
        self.assertEqual(report["mode"], "applied")
        self.assertEqual(
            (self.target / "products" / "photo.bin").read_bytes(),
            b"kramo-media",
        )

    def test_different_existing_target_file_is_never_overwritten(self):
        manifest = build_media_manifest(["products/photo.bin"], self.source)
        target_file = self.target / "products" / "photo.bin"
        target_file.parent.mkdir(parents=True)
        target_file.write_bytes(b"customer-data")
        with self.assertRaisesRegex(MediaMigrationError, "collision"):
            copy_media_manifest(self.source, self.target, manifest, apply=True)
        self.assertEqual(target_file.read_bytes(), b"customer-data")

    def test_identical_existing_target_file_is_preserved(self):
        manifest = build_media_manifest(["products/photo.bin"], self.source)
        target_file = self.target / "products" / "photo.bin"
        target_file.parent.mkdir(parents=True)
        target_file.write_bytes(b"kramo-media")
        report = copy_media_manifest(self.source, self.target, manifest, apply=True)
        self.assertEqual(report["already_identical"], ["products/photo.bin"])
