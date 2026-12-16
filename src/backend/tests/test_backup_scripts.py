"""Host-side backup retention (issue #110): dry-run by default, protects
the newest backups, never touches unrecognised files, fails loudly."""

import os
import subprocess
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def _age(path: Path, days: int):
    old = time.time() - days * 86400
    os.utime(path, (old, old))


def _run(script, root, *args, env_extra=None):
    # Fixture dumps are not real pg dumps: stub the verified-newest gate
    # verifier (the gate itself, incl. a failing verifier, is covered by
    # scripts/test-prune-backups.sh). Non-empty dumps are still enforced
    # by the script before the verifier runs.
    env = {
        **os.environ,
        "BACKUP_DIR": str(root),
        "BACKUP_VERIFY_CMD": "true",
        **(env_extra or {}),
    }
    return subprocess.run(
        ["sh", str(SCRIPTS / script), *args],
        capture_output=True,
        text=True,
        env=env,
    )


def _fixture(tmp_path):
    old_dir = tmp_path / "2026-11-01T021800Z"
    old_dir.mkdir()
    (old_dir / "alcove.dump").write_bytes(b"x")
    _age(old_dir, 40)
    new_dir = tmp_path / "2026-12-15T021800Z"
    new_dir.mkdir()
    # Verified-newest gate (#110): the newest backup must carry both dumps.
    (new_dir / "alcove.dump").write_bytes(b"x")
    (new_dir / "keycloak.dump").write_bytes(b"x")
    flat_old = tmp_path / "pad-20261101T040000Z.dump"
    flat_old.write_bytes(b"x")
    _age(flat_old, 40)
    # Newest flat dump of each prefix is always protected (#110).
    (tmp_path / "pad-20261215T040000Z.dump").write_bytes(b"x")
    predeploy = tmp_path / "predeploy-abc-2026-11-01T000000Z"
    predeploy.mkdir()
    _age(predeploy, 40)
    env_file = tmp_path / "alcove.env-predeploy-20261101"
    env_file.write_bytes(b"x")
    _age(env_file, 40)
    return old_dir, new_dir, flat_old, predeploy, env_file


def test_prune_dry_run_removes_nothing(tmp_path):
    old_dir, new_dir, flat_old, predeploy, env_file = _fixture(tmp_path)
    result = _run("prune-backups.sh", tmp_path, env_extra={"BACKUP_KEEP_MIN": "1"})
    assert result.returncode == 0
    assert "DRY-RUN" in result.stdout
    assert old_dir.exists() and flat_old.exists()


def test_prune_apply_removes_only_recognised_old_items(tmp_path):
    old_dir, new_dir, flat_old, predeploy, env_file = _fixture(tmp_path)
    result = _run(
        "prune-backups.sh", tmp_path, "--apply", env_extra={"BACKUP_KEEP_MIN": "1"}
    )
    assert result.returncode == 0, result.stderr
    assert not old_dir.exists()
    assert not flat_old.exists()
    assert new_dir.exists()
    assert (tmp_path / "pad-20261215T040000Z.dump").exists(), "newest flat kept"
    assert predeploy.exists(), "predeploy without alcove.dump is never pruned"
    assert env_file.exists(), "env snapshots are never pruned"


def test_prune_protects_newest_even_when_all_old(tmp_path):
    # Backup timer broken for a month: retention must not delete the last
    # recovery points just because they aged past KEEP_DAYS.
    dirs = []
    for day in ("01", "02", "03"):
        d = tmp_path / f"2026-11-{day}T021800Z"
        d.mkdir()
        (d / "alcove.dump").write_bytes(b"x")
        (d / "keycloak.dump").write_bytes(b"x")
        _age(d, 40)
        dirs.append(d)
    result = _run(
        "prune-backups.sh", tmp_path, "--apply", env_extra={"BACKUP_KEEP_MIN": "2"}
    )
    assert result.returncode == 0, result.stderr
    assert not dirs[0].exists()
    assert dirs[1].exists() and dirs[2].exists()


def test_prune_refuses_unsafe_root(tmp_path):
    result = _run("prune-backups.sh", "/srv")
    assert result.returncode == 2


def test_restore_drill_picks_newest_and_fails_loudly_without_backup(tmp_path):
    result = _run("restore-drill.sh", tmp_path)
    assert result.returncode == 1
    assert "no timestamped backup" in result.stderr


def test_prune_refuses_when_newest_backup_incomplete(tmp_path):
    # Verified-newest gate (#110): an incomplete newest backup means the
    # backup chain is broken; prune nothing and fail loudly.
    old_dir, new_dir, flat_old, predeploy, env_file = _fixture(tmp_path)
    (new_dir / "keycloak.dump").unlink()
    result = _run(
        "prune-backups.sh", tmp_path, "--apply", env_extra={"BACKUP_KEEP_MIN": "1"}
    )
    assert result.returncode == 1
    assert "missing/empty keycloak.dump" in result.stdout
    assert old_dir.exists() and flat_old.exists()
