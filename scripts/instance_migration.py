#!/usr/bin/env python3
"""Complete Alcove instance migration: export / inspect / import / verify.

Issue #267 (Agent + Europe Compliant backlog). Alcove is never offered as a
public SaaS: this tool moves a whole self-managed (or client-hosted,
operator-managed) instance from one machine to another, or lets a client
leave with everything. It complements, and does not replace:

- the per-user open-format export (docs/EXPORT.md, issue #59), which is
  owner-scoped and secret-free by design;
- the daily backup (scripts/backup-codicam.sh), whose directory layout this
  bundle deliberately reuses (``alcove.dump``, ``keycloak.dump``,
  ``pads.tgz``, ``environment.env``, ``SHA256SUMS``), so an extracted bundle
  can also be checked with scripts/verify-restore.sh;
- the reproducible install (docs/INSTALL_CLIENT.md, issue #258), which
  creates the fresh target instance this tool then imports into.

A bundle is a ``.tar.gz`` (mode 0600) containing both PostgreSQL dumps
(Alcove + Keycloak: accounts, password hashes, MFA enrolments, realm and
client configuration, roles, workspaces, pads, sharing, comments,
flashcards/FSRS state, attachments metadata, API/MCP token *hashes*,
webhooks, audit journal, embeddings), the ``pads/`` data directory, the
instance ``.env`` (unless ``--exclude-secrets``), the compose file when
known, and a versioned ``manifest.json`` with per-table row counts and the
explicit list of what is *not* migrated.

SECURITY: a bundle with secrets is as sensitive as the instance itself.
It is written 0600 with a ``.sha256`` sidecar; encrypt it before it leaves
the machine (age, gpg, Borg, ...). Nothing in this tool prints secret
values. ``--exclude-secrets`` produces a bundle whose ``environment.env``
is a redacted template (keys only); importing it keeps the target ``.env``
and the operator must reconcile Keycloak client secrets by hand.

Usage (compose instance, the normal case)::

    python3 scripts/instance_migration.py export \
        --env-file .env --compose-file docker-compose.codicam.yml \
        --project alcove --stop-app --output /srv/alcove-migration.tar.gz
    python3 scripts/instance_migration.py inspect /srv/alcove-migration.tar.gz
    python3 scripts/instance_migration.py import /srv/alcove-migration.tar.gz \
        --env-file .env --compose-file docker-compose.codicam.yml \
        --project alcove --dry-run
    python3 scripts/instance_migration.py import /srv/alcove-migration.tar.gz \
        --env-file .env --compose-file docker-compose.codicam.yml \
        --project alcove --confirm-replace-instance

Direct mode (``--alcove-dsn`` / ``--keycloak-dsn`` / ``--data-dir``) talks
to PostgreSQL with the local ``psql``/``pg_dump``/``pg_restore`` clients
instead of ``docker compose exec``; it is what the isolated round-trip
proof uses, and it suits external-database installs. DSNs are never
printed. See docs/INSTANCE_MIGRATION.md for the full client procedure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

MANIFEST_FORMAT = "alcove.instance-migration/v1"
BUNDLE_FILES = ("alcove.dump", "keycloak.dump", "pads.tgz", "environment.env")
# Tables whose presence proves this is really an Alcove database.
CORE_ALCOVE_TABLES = ("users", "pads", "pad_members", "workspaces",
                      "workspace_members", "flashcards", "pad_comments")

NOT_MIGRATED = [
    "Redis contents (cache, presence, live sessions): rebuilt empty; "
    "users simply sign in again.",
    "Ollama models: several GB, re-pull on the target "
    "(docs/INSTALL_CLIENT.md); embeddings themselves ARE migrated, so "
    "RAG works again as soon as the same embedding model is pulled.",
    "TLS certificates, DNS records and reverse-proxy configuration of "
    "the source machine: the target install recreates its own.",
    "In-flight work at export time (open WebSockets, running AI "
    "generations, queued webhook deliveries not yet persisted).",
    "Host-level state: systemd timers, Borg repositories, Docker images "
    "and volumes other than the pads data directory.",
]

SECRETS_NOTE = (
    "environment.env contains the instance secrets (database passwords, "
    "Keycloak client secret, session signing keys, SMTP credentials). "
    "API/MCP token hashes and webhook secrets travel inside the Alcove "
    "dump, so existing tokens keep working after migration; revoke them "
    "in Settings if that is not wanted. Keycloak password hashes and "
    "TOTP enrolments travel inside the Keycloak dump, so users keep "
    "their passwords and MFA."
)


class MigrationError(Exception):
    pass


def log(message: str) -> None:
    print(message, flush=True)


def run(cmd, *, input_bytes=None, capture=True, check=True):
    """Run a command; never echo it (DSNs may carry passwords)."""
    result = subprocess.run(
        cmd,
        input=input_bytes,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and result.returncode != 0:
        stderr = (result.stderr or b"").decode("utf-8", "replace").strip()
        raise MigrationError(
            f"command failed ({cmd[0]} ..., exit {result.returncode}): {stderr[-2000:]}"
        )
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_env_file(path: Path) -> dict:
    values = {}
    if not path or not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def redact_env(text: str) -> str:
    """Keep keys and comments, replace every value. Never returns a secret."""
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0]
            out.append(f"{key}=__REPLACE_ME__")
        else:
            out.append(line)
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------
# Instance access: compose exec, or direct PostgreSQL clients.
# --------------------------------------------------------------------------

class Instance:
    """One Alcove instance: two databases, a data dir, an env file."""

    def __init__(self, args):
        self.env_file = Path(args.env_file) if getattr(args, "env_file", None) else None
        self.env = parse_env_file(self.env_file) if self.env_file else {}
        self.alcove_dsn = getattr(args, "alcove_dsn", None)
        self.keycloak_dsn = getattr(args, "keycloak_dsn", None)
        self.direct = bool(self.alcove_dsn or self.keycloak_dsn)
        self.project = getattr(args, "project", None) or self.env.get(
            "COMPOSE_PROJECT_NAME", "alcove")
        compose_files = getattr(args, "compose_file", None) or []
        if isinstance(compose_files, str):
            compose_files = compose_files.split(":")
        self.compose_files = [Path(p) for p in compose_files if p]
        data_dir = getattr(args, "data_dir", None) or self.env.get("DATA_DIR")
        self.data_dir = Path(data_dir) if data_dir else None
        self.backup_dir = Path(
            getattr(args, "backup_dir", None)
            or self.env.get("BACKUP_DIR")
            or (self.data_dir.parent / "backups" if self.data_dir else "backups")
        )

    # -- plumbing ------------------------------------------------------
    def _compose(self, *extra):
        cmd = ["docker", "compose"]
        if self.env_file:
            cmd += ["--env-file", str(self.env_file)]
        cmd += ["-p", self.project]
        for compose_file in self.compose_files:
            cmd += ["-f", str(compose_file)]
        return cmd + list(extra)

    def _db_target(self, which):
        """(service, user, dbname, dsn) for 'alcove' or 'keycloak'."""
        if which == "alcove":
            return ("postgres", self.env.get("POSTGRES_USER", "pad"),
                    self.env.get("POSTGRES_DB", "pad"), self.alcove_dsn)
        return ("keycloak-postgres", self.env.get("KEYCLOAK_DB_USER", "keycloak"),
                self.env.get("KEYCLOAK_DB_NAME", "keycloak"), self.keycloak_dsn)

    def psql(self, which, sql):
        service, user, dbname, dsn = self._db_target(which)
        if self.direct:
            if not dsn:
                raise MigrationError(f"direct mode needs a DSN for the {which} database")
            cmd = ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-At", dsn, "-c", sql]
        else:
            cmd = self._compose("exec", "-T", service, "psql", "-X", "-q",
                                "-v", "ON_ERROR_STOP=1", "-At",
                                "-U", user, "-d", dbname, "-c", sql)
        return run(cmd).stdout.decode("utf-8", "replace").strip()

    def counts(self, which):
        """Row counts for every table of the instance schema."""
        schema = "pad_ws" if which == "alcove" else "public"
        listing = self.psql(
            which,
            "SELECT tablename FROM pg_tables WHERE schemaname = '%s' "
            "ORDER BY tablename" % schema,
        )
        tables = [t for t in listing.splitlines() if t.strip()]
        if which == "alcove":
            missing = [t for t in CORE_ALCOVE_TABLES if t not in tables]
            if missing:
                raise MigrationError(
                    "target/source Alcove database is missing core tables "
                    f"{missing}; is this really an Alcove instance?"
                )
        result = {}
        for table in tables:
            if not re.fullmatch(r"[A-Za-z0-9_]+", table):
                continue
            result[table] = int(self.psql(
                which, f'SELECT count(*) FROM "{schema}"."{table}"'))
        return result

    def alembic_revision(self):
        try:
            value = self.psql(
                "alcove",
                "SELECT version_num FROM pad_ws.alembic_version ORDER BY 1",
            )
            return value.splitlines() if value else []
        except MigrationError:
            return []

    def dump(self, which, dest: Path):
        service, user, dbname, dsn = self._db_target(which)
        if self.direct:
            if not dsn:
                raise MigrationError(f"direct mode needs a DSN for the {which} database")
            cmd = ["pg_dump", "--format=custom", "--no-owner", "--no-acl", dsn]
        else:
            cmd = self._compose("exec", "-T", service, "pg_dump",
                                "--format=custom", "--no-owner", "--no-acl",
                                "-U", user, dbname)
        with dest.open("wb") as handle:
            result = subprocess.run(cmd, stdout=handle, stderr=subprocess.PIPE)
        if result.returncode != 0:
            raise MigrationError(
                f"pg_dump of the {which} database failed: "
                + result.stderr.decode("utf-8", "replace")[-1000:])
        if dest.stat().st_size == 0:
            raise MigrationError(f"pg_dump of the {which} database produced an empty file")

    def restore(self, which, source: Path):
        service, user, dbname, dsn = self._db_target(which)
        if self.direct:
            if not dsn:
                raise MigrationError(f"direct mode needs a DSN for the {which} database")
            cmd = ["pg_restore", "--clean", "--if-exists", "--no-owner",
                   "--no-acl", "--exit-on-error", "-d", dsn, str(source)]
            run(cmd)
        else:
            cmd = self._compose("exec", "-T", service, "pg_restore",
                                "--clean", "--if-exists", "--no-owner",
                                "--no-acl", "--exit-on-error",
                                "-U", user, "-d", dbname)
            run(cmd, input_bytes=source.read_bytes())

    def stop_app(self):
        if self.direct:
            log("direct mode: not stopping anything; make sure the Alcove "
                "and Keycloak processes are stopped before continuing")
            return
        log("stopping pad and keycloak (databases stay up)")
        run(self._compose("stop", "pad", "keycloak"), check=False)

    def start_app(self):
        if self.direct:
            return
        log("starting pad and keycloak")
        run(self._compose("up", "-d", "pad", "keycloak"), check=False)


# --------------------------------------------------------------------------
# Bundle handling
# --------------------------------------------------------------------------

def pads_inventory(pads_dir: Path):
    files = [p for p in pads_dir.rglob("*") if p.is_file()] if pads_dir.is_dir() else []
    return {
        "files": len(files),
        "bytes": sum(p.stat().st_size for p in files),
    }


def write_checksums(directory: Path, names):
    lines = [f"{sha256_file(directory / name)}  {name}" for name in sorted(names)]
    (directory / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify_checksums(directory: Path):
    sums = directory / "SHA256SUMS"
    if not sums.is_file():
        raise MigrationError("SHA256SUMS missing from bundle")
    checked = []
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, _, name = line.partition("  ")
        name = name.strip().lstrip("*")
        target = directory / name
        if not target.is_file():
            raise MigrationError(f"bundle file listed in SHA256SUMS is missing: {name}")
        if sha256_file(target) != expected.strip():
            raise MigrationError(f"checksum mismatch: {name} (bundle is corrupt)")
        checked.append(name)
    return checked


def safe_extract(bundle: Path, dest: Path):
    """Extract a bundle tarball, refusing traversal, links and devices."""
    with tarfile.open(bundle, "r:*") as archive:
        for member in archive.getmembers():
            name = member.name
            if name.startswith("/") or ".." in Path(name).parts:
                raise MigrationError(f"unsafe path in bundle: {name}")
            if member.issym() or member.islnk() or member.isdev():
                raise MigrationError(f"link/device entry in bundle: {name}")
            if not (member.isfile() or member.isdir()):
                raise MigrationError(f"unsupported entry in bundle: {name}")
        archive.extractall(dest)  # members validated above


def load_bundle(path: Path, workdir: Path):
    """Return (directory, manifest) for a bundle tarball or directory."""
    if path.is_dir():
        directory = path
    elif path.is_file():
        directory = workdir / "bundle"
        directory.mkdir(parents=True)
        safe_extract(path, directory)
        # Tolerate a single wrapping directory.
        entries = [p for p in directory.iterdir()]
        if len(entries) == 1 and entries[0].is_dir() and \
                (entries[0] / "manifest.json").is_file():
            directory = entries[0]
    else:
        raise MigrationError(f"bundle not found: {path}")
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise MigrationError("manifest.json missing: not an Alcove instance bundle")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != MANIFEST_FORMAT:
        raise MigrationError(
            f"unsupported bundle format: {manifest.get('format')!r} "
            f"(expected {MANIFEST_FORMAT})")
    for name in BUNDLE_FILES:
        if not (directory / name).is_file():
            raise MigrationError(f"bundle is incomplete: {name} missing")
    return directory, manifest


def check_dump_readable(directory: Path, no_pg_check: bool):
    if no_pg_check:
        log("pg_restore --list check skipped (--no-pg-check)")
        return
    if not shutil.which("pg_restore"):
        raise MigrationError(
            "pg_restore not found on this machine; install the PostgreSQL "
            "client tools or re-run with --no-pg-check (manifest and "
            "checksums are still verified)")
    for name in ("alcove.dump", "keycloak.dump"):
        run(["pg_restore", "--list", str(directory / name)])
    log("dumps readable by pg_restore: OK")


def inspect_bundle(path: Path, no_pg_check=False):
    with tempfile.TemporaryDirectory(prefix="alcove-migration-") as tmp:
        directory, manifest = load_bundle(path, Path(tmp))
        checked = verify_checksums(directory)
        check_dump_readable(directory, no_pg_check)
        return manifest, checked


def print_manifest_summary(manifest):
    log(f"bundle format: {manifest['format']}")
    log(f"exported at:   {manifest.get('exported_at')}")
    log(f"source:        git={manifest.get('source', {}).get('git_revision')} "
        f"image={manifest.get('source', {}).get('runtime_image')} "
        f"alembic={manifest.get('source', {}).get('alembic_revisions')}")
    log(f"secrets in bundle: {manifest.get('secrets_included')}")
    for which in ("alcove", "keycloak"):
        counts = manifest.get("counts", {}).get(which, {})
        total = sum(counts.values())
        log(f"{which} tables: {len(counts)} tables, {total} rows")
        interesting = {k: counts[k] for k in
                       ("users", "pads", "workspaces", "workspace_members",
                        "pad_members", "flashcards", "pad_comments",
                        "api_tokens", "mcp_api_keys", "share_links",
                        "user_entity", "realm") if k in counts}
        if interesting:
            log(f"  key counts: {interesting}")
    pads = manifest.get("pads", {})
    log(f"pads data directory: {pads.get('files')} files, {pads.get('bytes')} bytes")
    log("not migrated (explicit losses/degradations):")
    for item in manifest.get("not_migrated", []):
        log(f"  - {item}")


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_export(args):
    started = time.monotonic()
    instance = Instance(args)
    if not instance.data_dir:
        raise MigrationError("DATA_DIR unknown: pass --data-dir or an --env-file with DATA_DIR")
    pads_dir = instance.data_dir / "pads"
    output = Path(args.output)
    if output.exists() and not args.force:
        raise MigrationError(f"output already exists: {output} (use --force to replace)")
    output.parent.mkdir(parents=True, exist_ok=True)

    stopped = False
    try:
        if args.stop_app:
            instance.stop_app()
            stopped = True
        else:
            log("warning: exporting without --stop-app; each dump is "
                "transaction-consistent but the two databases and the "
                "pads directory are not captured at the same instant")
        counts = {"alcove": instance.counts("alcove"),
                  "keycloak": instance.counts("keycloak")}
        with tempfile.TemporaryDirectory(prefix="alcove-migration-") as tmp:
            staging = Path(tmp) / "bundle"
            staging.mkdir()
            os.chmod(staging, 0o700)
            instance.dump("alcove", staging / "alcove.dump")
            instance.dump("keycloak", staging / "keycloak.dump")
            pads_dir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(staging / "pads.tgz", "w:gz") as archive:
                archive.add(pads_dir, arcname="pads")
            if instance.env_file and instance.env_file.is_file():
                env_text = instance.env_file.read_text(encoding="utf-8", errors="replace")
            else:
                env_text = "# no env file was available at export time\n"
            if args.exclude_secrets:
                env_text = redact_env(env_text)
            env_path = staging / "environment.env"
            env_path.write_text(env_text, encoding="utf-8")
            os.chmod(env_path, 0o600)
            keys = sorted(parse_env_file(env_path).keys())
            (staging / "environment-keys.txt").write_text(
                "\n".join(keys) + "\n", encoding="utf-8")
            extra_files = []
            for compose_file in instance.compose_files:
                if compose_file.is_file():
                    shutil.copyfile(compose_file, staging / compose_file.name)
                    extra_files.append(compose_file.name)
            git_revision = None
            repo = Path(args.repo) if args.repo else Path.cwd()
            probe = run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                        check=False)
            if probe.returncode == 0:
                git_revision = probe.stdout.decode().strip()
            manifest = {
                "format": MANIFEST_FORMAT,
                "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "source": {
                    "git_revision": git_revision,
                    "runtime_image": args.runtime_image,
                    "alembic_revisions": instance.alembic_revision(),
                    "compose_project": instance.project if not instance.direct else None,
                    "mode": "direct" if instance.direct else "compose",
                },
                "secrets_included": not args.exclude_secrets,
                "secrets_note": SECRETS_NOTE,
                "counts": counts,
                "pads": pads_inventory(pads_dir),
                "environment_keys": keys,
                "not_migrated": NOT_MIGRATED,
                "restore_hint": (
                    "Install a fresh instance (docs/INSTALL_CLIENT.md), then "
                    "run instance_migration.py import with --dry-run first. "
                    "Full procedure: docs/INSTANCE_MIGRATION.md."),
            }
            (staging / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
            names = list(BUNDLE_FILES) + ["manifest.json", "environment-keys.txt"] + extra_files
            write_checksums(staging, names)
            tmp_output = output.with_suffix(output.suffix + ".tmp")
            with tarfile.open(tmp_output, "w:gz") as archive:
                for entry in sorted(staging.iterdir()):
                    archive.add(entry, arcname=entry.name)
            os.chmod(tmp_output, 0o600)
            tmp_output.replace(output)
    finally:
        if stopped:
            instance.start_app()
    sidecar = output.with_suffix(output.suffix + ".sha256")
    sidecar.write_text(f"{sha256_file(output)}  {output.name}\n", encoding="utf-8")
    os.chmod(sidecar, 0o600)
    elapsed = time.monotonic() - started
    log(f"instance bundle written: {output} ({output.stat().st_size} bytes, "
        f"{elapsed:.1f}s)")
    print_manifest_summary(manifest)
    if not args.exclude_secrets:
        log("WARNING: this bundle contains secrets. Encrypt it before it "
            "leaves this machine and store it like a backup.")
    return 0


def cmd_inspect(args):
    started = time.monotonic()
    manifest, checked = inspect_bundle(Path(args.bundle), args.no_pg_check)
    print_manifest_summary(manifest)
    log(f"checksums verified: {len(checked)} files OK "
        f"({time.monotonic() - started:.1f}s)")
    return 0


def compare_counts(manifest, instance):
    """Return list of (db, table, expected, actual) mismatches."""
    mismatches = []
    for which in ("alcove", "keycloak"):
        expected = manifest.get("counts", {}).get(which, {})
        actual = instance.counts(which)
        for table in sorted(set(expected) | set(actual)):
            if expected.get(table) != actual.get(table):
                mismatches.append((which, table, expected.get(table), actual.get(table)))
    return mismatches


def cmd_verify(args):
    instance = Instance(args)
    with tempfile.TemporaryDirectory(prefix="alcove-migration-") as tmp:
        _, manifest = load_bundle(Path(args.bundle), Path(tmp))
    mismatches = compare_counts(manifest, instance)
    if mismatches:
        for which, table, expected, actual in mismatches:
            log(f"MISMATCH {which}.{table}: bundle={expected} instance={actual}")
        raise MigrationError(f"{len(mismatches)} table count(s) differ from the bundle")
    log("all table counts match the bundle manifest: zero-loss check OK")
    return 0


def cmd_import(args):
    started = time.monotonic()
    instance = Instance(args)
    if not instance.data_dir:
        raise MigrationError("DATA_DIR unknown: pass --data-dir or an --env-file with DATA_DIR")
    bundle = Path(args.bundle)
    with tempfile.TemporaryDirectory(prefix="alcove-migration-") as tmp:
        directory, manifest = load_bundle(bundle, Path(tmp))
        verify_checksums(directory)
        check_dump_readable(directory, args.no_pg_check)
        print_manifest_summary(manifest)

        log("target instance current counts (these will be replaced):")
        target_counts = {}
        for which in ("alcove", "keycloak"):
            try:
                target_counts[which] = instance.counts(which)
            except MigrationError as exc:
                if which == "alcove":
                    log(f"  alcove: not an Alcove database yet ({exc})")
                    target_counts[which] = {}
                else:
                    raise
            interesting = {k: target_counts[which][k] for k in
                           ("users", "pads", "user_entity", "realm")
                           if k in target_counts[which]}
            log(f"  {which}: {sum(target_counts[which].values())} rows {interesting}")

        if args.dry_run:
            log("dry-run: bundle is valid, target was only read, nothing written.")
            log("plan: safety backup of target -> stop pad/keycloak -> "
                "restore both dumps (--clean) -> swap pads/ directory "
                "(old one kept aside) -> env handling -> restart -> "
                "verify counts against manifest")
            return 0
        if not args.confirm_replace_instance:
            raise MigrationError(
                "refusing to replace the target instance without "
                "--confirm-replace-instance (run with --dry-run first)")

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        if not args.skip_safety_backup:
            safety = instance.backup_dir / f"pre-migration-{stamp}.tar.gz"
            log(f"safety backup of the target instance first: {safety}")
            safety_args = argparse.Namespace(
                env_file=args.env_file, compose_file=args.compose_file,
                project=args.project, alcove_dsn=args.alcove_dsn,
                keycloak_dsn=args.keycloak_dsn, data_dir=args.data_dir,
                backup_dir=args.backup_dir, output=str(safety),
                exclude_secrets=False, stop_app=False, force=False,
                repo=args.repo, runtime_image=None)
            cmd_export(safety_args)
        else:
            log("WARNING: --skip-safety-backup: the current target state "
                "will not be recoverable after this import")

        instance.stop_app()
        try:
            log("restoring Alcove database")
            instance.restore("alcove", directory / "alcove.dump")
            log("restoring Keycloak database")
            instance.restore("keycloak", directory / "keycloak.dump")

            pads_dir = instance.data_dir / "pads"
            if pads_dir.exists() and any(pads_dir.iterdir()):
                aside = instance.data_dir / f"pads.pre-migration-{stamp}"
                log(f"keeping current pads directory aside: {aside}")
                pads_dir.rename(aside)
            elif pads_dir.exists():
                pads_dir.rmdir()
            instance.data_dir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(directory / "pads.tgz", "r:*") as archive:
                for member in archive.getmembers():
                    if member.name.startswith("/") or ".." in Path(member.name).parts \
                            or member.issym() or member.islnk() or member.isdev():
                        raise MigrationError(f"unsafe pads entry: {member.name}")
                archive.extractall(instance.data_dir)
            inventory = pads_inventory(pads_dir)
            expected_pads = manifest.get("pads", {})
            if inventory != expected_pads:
                raise MigrationError(
                    f"pads inventory mismatch after restore: {inventory} "
                    f"!= manifest {expected_pads}")
            log(f"pads directory restored: {inventory['files']} files, "
                f"{inventory['bytes']} bytes")

            bundle_env = (directory / "environment.env").read_text(
                encoding="utf-8", errors="replace")
            if instance.env_file:
                if args.restore_env:
                    if not manifest.get("secrets_included"):
                        raise MigrationError(
                            "--restore-env with a secrets-free bundle would "
                            "install a redacted template; refusing")
                    backup_env = instance.env_file.with_suffix(
                        instance.env_file.suffix + f".pre-migration-{stamp}")
                    if instance.env_file.is_file():
                        shutil.copyfile(instance.env_file, backup_env)
                        os.chmod(backup_env, 0o600)
                    instance.env_file.write_text(bundle_env, encoding="utf-8")
                    os.chmod(instance.env_file, 0o600)
                    log(f"environment restored from bundle (previous kept "
                        f"as {backup_env.name}); check domains/URLs in it "
                        "before exposing the instance")
                else:
                    aside_env = instance.env_file.with_suffix(
                        instance.env_file.suffix + f".migrated-{stamp}")
                    aside_env.write_text(bundle_env, encoding="utf-8")
                    os.chmod(aside_env, 0o600)
                    log(f"target .env kept; bundle environment written to "
                        f"{aside_env.name} for review. If Keycloak client "
                        "secrets differ between source and target, copy "
                        "them over or re-run with --restore-env.")
        finally:
            instance.start_app()

        mismatches = compare_counts(manifest, instance)
        if mismatches:
            for which, table, expected, actual in mismatches:
                log(f"MISMATCH {which}.{table}: bundle={expected} instance={actual}")
            raise MigrationError(
                f"import finished but {len(mismatches)} table count(s) "
                "differ from the bundle; investigate before use")
    elapsed = time.monotonic() - started
    log(f"instance import complete and verified: all counts match the "
        f"bundle ({elapsed:.1f}s)")
    return 0


def add_instance_arguments(parser):
    parser.add_argument("--env-file", help="instance .env (compose mode; "
                        "also provides DATA_DIR/BACKUP_DIR)")
    parser.add_argument("--compose-file", action="append", default=[],
                        help="compose file (repeatable)")
    parser.add_argument("--project", help="compose project name")
    parser.add_argument("--alcove-dsn", help="direct mode: Alcove PostgreSQL DSN")
    parser.add_argument("--keycloak-dsn", help="direct mode: Keycloak PostgreSQL DSN")
    parser.add_argument("--data-dir", help="instance data directory (contains pads/)")
    parser.add_argument("--backup-dir", help="where the pre-import safety backup goes")
    parser.add_argument("--repo", help="repo checkout for git revision (default: cwd)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="export a whole instance to a bundle")
    add_instance_arguments(p_export)
    p_export.add_argument("--output", required=True)
    p_export.add_argument("--exclude-secrets", action="store_true",
                          help="redact environment.env to keys only")
    p_export.add_argument("--stop-app", action="store_true",
                          help="stop pad+keycloak during capture (recommended)")
    p_export.add_argument("--force", action="store_true", help="replace output")
    p_export.add_argument("--runtime-image", help="runtime image reference to record")
    p_export.set_defaults(func=cmd_export)

    p_inspect = sub.add_parser("inspect", help="validate a bundle, write nothing")
    p_inspect.add_argument("bundle")
    p_inspect.add_argument("--no-pg-check", action="store_true")
    p_inspect.set_defaults(func=cmd_inspect)

    p_import = sub.add_parser("import", help="import a bundle into an instance")
    add_instance_arguments(p_import)
    p_import.add_argument("bundle")
    p_import.add_argument("--dry-run", action="store_true",
                          help="validate bundle + show target counts, write nothing")
    p_import.add_argument("--confirm-replace-instance", action="store_true",
                          help="required for a real import: target data is replaced")
    p_import.add_argument("--restore-env", action="store_true",
                          help="install the bundle environment.env as the target .env")
    p_import.add_argument("--skip-safety-backup", action="store_true",
                          help="do not export the target first (not recommended)")
    p_import.add_argument("--no-pg-check", action="store_true")
    p_import.set_defaults(func=cmd_import)

    p_verify = sub.add_parser("verify", help="compare instance counts to a bundle")
    add_instance_arguments(p_verify)
    p_verify.add_argument("bundle")
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except MigrationError as exc:
        print(f"instance-migration: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
