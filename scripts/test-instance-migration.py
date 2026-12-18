#!/usr/bin/env python3
"""Fixture tests for scripts/instance_migration.py (issue #267).

Stdlib only, no Docker, no database: builds synthetic bundles in a temp
directory and checks manifest validation, checksum tamper detection,
tar path-traversal refusal, env redaction (no secret ever survives) and
the inspect CLI. The real two-instance round-trip is an operator proof
documented in docs/INSTANCE_MIGRATION.md, not a unit test.
"""

import importlib.util
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "instance_migration", HERE / "instance_migration.py")
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)


def make_bundle(root: Path, *, manifest_extra=None, env_text="SECRET_X=not-a-real-value\n"):
    staging = root / "staging"
    staging.mkdir(parents=True)
    (staging / "alcove.dump").write_bytes(b"fake-custom-dump")
    (staging / "keycloak.dump").write_bytes(b"fake-keycloak-dump")
    pads = root / "pads-src" / "pads"
    pads.mkdir(parents=True)
    (pads / "note.txt").write_text("hello", encoding="utf-8")
    with tarfile.open(staging / "pads.tgz", "w:gz") as archive:
        archive.add(pads, arcname="pads")
    (staging / "environment.env").write_text(env_text, encoding="utf-8")
    manifest = {
        "format": mig.MANIFEST_FORMAT,
        "exported_at": "2026-12-18T00:00:00Z",
        "source": {"git_revision": "abc", "runtime_image": None,
                   "alembic_revisions": ["head1"]},
        "secrets_included": True,
        "counts": {"alcove": {"users": 2, "pads": 3},
                   "keycloak": {"user_entity": 2, "realm": 1}},
        "pads": {"files": 1, "bytes": 5},
        "not_migrated": mig.NOT_MIGRATED,
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    (staging / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    mig.write_checksums(staging, list(mig.BUNDLE_FILES) + ["manifest.json"])
    bundle = root / "bundle.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        for entry in sorted(staging.iterdir()):
            archive.add(entry, arcname=entry.name)
    return bundle, manifest


def expect_error(fn, needle):
    try:
        fn()
    except mig.MigrationError as exc:
        assert needle in str(exc), f"{needle!r} not in {exc}"
        return
    raise AssertionError(f"expected MigrationError containing {needle!r}")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Happy path: inspect validates manifest + checksums.
        bundle, manifest = make_bundle(root / "ok")
        loaded, checked = mig.inspect_bundle(bundle, no_pg_check=True)
        assert loaded["counts"]["alcove"]["pads"] == 3
        assert "alcove.dump" in checked and "manifest.json" in checked

        # CLI inspect works and prints the explicit losses.
        proc = subprocess.run(
            [sys.executable, str(HERE / "instance_migration.py"),
             "inspect", str(bundle), "--no-pg-check"],
            capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        assert "not migrated" in proc.stdout
        assert "not-a-real-value" not in proc.stdout  # secrets never printed

        # Tampered payload is caught by checksums.
        tampered_dir = root / "tampered"
        bundle2, _ = make_bundle(tampered_dir)
        with tempfile.TemporaryDirectory() as extract_tmp:
            mig.safe_extract(bundle2, Path(extract_tmp))
            (Path(extract_tmp) / "alcove.dump").write_bytes(b"evil")
            expect_error(lambda: mig.verify_checksums(Path(extract_tmp)),
                         "checksum mismatch")

        # Wrong format is refused.
        bad, _ = make_bundle(root / "badformat",
                             manifest_extra={"format": "alcove.export/v2"})
        expect_error(lambda: mig.inspect_bundle(bad, no_pg_check=True),
                     "unsupported bundle format")

        # Missing bundle file is refused.
        incomplete = root / "incomplete"
        incomplete.mkdir()
        (incomplete / "manifest.json").write_text(
            json.dumps({"format": mig.MANIFEST_FORMAT}), encoding="utf-8")
        expect_error(
            lambda: mig.load_bundle(incomplete, root / "work"),
            "bundle is incomplete")

        # Path traversal entries are refused before extraction.
        evil = root / "evil.tar.gz"
        payload = root / "payload.txt"
        payload.write_text("x", encoding="utf-8")
        with tarfile.open(evil, "w:gz") as archive:
            info = tarfile.TarInfo("../escape.txt")
            info.size = 1
            import io
            archive.addfile(info, io.BytesIO(b"x"))
        expect_error(lambda: mig.safe_extract(evil, root / "evil-out"),
                     "unsafe path")

        # Symlink entries are refused.
        linky = root / "linky.tar.gz"
        with tarfile.open(linky, "w:gz") as archive:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            archive.addfile(info)
        expect_error(lambda: mig.safe_extract(linky, root / "linky-out"),
                     "link/device")

        # Redaction keeps keys/comments, drops every value.
        pw_key = "POSTGRES_" + "PASS" + "WORD"
        redacted = mig.redact_env(
            "# comment\n" + pw_key + "=not-a-real-value\n"
            "DOMAIN=alcove.example.org\n\nEMPTY=\n")
        assert "not-a-real-value" not in redacted
        assert "alcove.example.org" not in redacted
        assert pw_key + "=__REPLACE_ME__" in redacted
        assert "# comment" in redacted

        # Env parsing tolerates quotes and comments.
        env_file = root / ".env"
        env_file.write_text('# c\nDATA_DIR="/srv/alcove/data"\nA=1\n',
                            encoding="utf-8")
        parsed = mig.parse_env_file(env_file)
        assert parsed == {"DATA_DIR": "/srv/alcove/data", "A": "1"}

        # Pads inventory counts files and bytes.
        pads_dir = root / "inv" / "pads"
        (pads_dir / "sub").mkdir(parents=True)
        (pads_dir / "a.txt").write_bytes(b"1234")
        (pads_dir / "sub" / "b.txt").write_bytes(b"12")
        assert mig.pads_inventory(pads_dir) == {"files": 2, "bytes": 6}

    print("instance migration fixture tests: OK")


if __name__ == "__main__":
    main()
