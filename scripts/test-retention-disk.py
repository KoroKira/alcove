#!/usr/bin/env python3
"""Fixture tests for retention-disk.py. Pure selection logic plus a
full dry-run/apply-refusal pass against a throwaway directory tree
and a stub docker command: never point this at real artefacts.
Usage: python3 scripts/test-retention-disk.py
"""

import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "retention_disk", HERE / "retention-disk.py")
ret = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ret)

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
PROD = "a" * 40
ROLLBACK = "b" * 40


def sha(n):
    return "%040x" % n


def image(n, age_days, tags=None, containers=0, unique=50_000_000):
    s = sha(n)
    return {
        "id": "sha256:%064x" % n, "sha": s,
        "tags": tags if tags is not None
        else ["ghcr.io/korokira/alcove:sha-" + s],
        "created": NOW - timedelta(days=age_days),
        "unique_bytes": unique, "size_bytes": 1_350_000_000,
        "containers": containers,
    }


def prod_image(age_days=60):
    im = image(0xA, age_days,
               tags=["ghcr.io/korokira/alcove:sha-" + PROD, "alcove:demo"])
    im["sha"] = PROD
    return im


def rollback_image(age_days=59):
    im = image(0xB, age_days,
               tags=["ghcr.io/korokira/alcove:sha-" + ROLLBACK])
    im["sha"] = ROLLBACK
    return im


class ImageSelectionTest(unittest.TestCase):
    def select(self, images):
        return ret.select_image_candidates(images, PROD, ROLLBACK, 5, 14, NOW)

    def test_prod_and_rollback_never_candidates_even_when_oldest(self):
        images = [prod_image(), rollback_image()] + \
            [image(n, n) for n in range(1, 8)]
        candidates, kept = self.select(images)
        cand_shas = {im["sha"] for im in candidates}
        self.assertNotIn(PROD, cand_shas)
        self.assertNotIn(ROLLBACK, cand_shas)
        reasons = {im["sha"]: im["reason"] for im in kept}
        self.assertEqual(reasons[PROD], "prod")
        self.assertEqual(reasons[ROLLBACK], "rollback")

    def test_keep_recent_or_young_union(self):
        # 8 images, newest first ages 0..7 then two old ones. The 6th
        # newest at 20 days is a candidate; a 10th at 3 days is kept
        # by age alone (most protective rule wins).
        images = [prod_image(0), rollback_image(0)]
        images += [image(n, n) for n in range(1, 6)]       # 5 newest slots
        images.append(image(100, 20))                        # old, not recent
        images.append(image(101, 3))                         # young, not recent
        candidates, kept = self.select(images)
        self.assertEqual([im["sha"] for im in candidates], [sha(100)])
        self.assertIn(sha(101), {im["sha"] for im in kept})

    def test_container_use_and_unmanaged_tag_pin(self):
        images = [prod_image(0), rollback_image(0)]
        images += [image(n, n) for n in range(1, 6)]
        images.append(image(200, 40, containers=1))
        images.append(image(201, 40, tags=[
            "ghcr.io/korokira/alcove:sha-" + sha(201), "alcove:mobile117"]))
        images.append(image(202, 40, tags=[
            "ghcr.io/korokira/alcove:sha-" + sha(202),
            "alcove:demo-%s-candidate" % sha(202)[:7]]))
        candidates, kept = self.select(images)
        # Only the image whose tags are all managed is a candidate.
        self.assertEqual([im["sha"] for im in candidates], [sha(202)])
        kept_shas = {im["sha"] for im in kept}
        self.assertIn(sha(200), kept_shas)
        self.assertIn(sha(201), kept_shas)


def predeploy(name, age_days, has_dump=True):
    return {"name": name, "path": "/backups/" + name,
            "mtime": NOW - timedelta(days=age_days),
            "size_bytes": 700_000_000, "size_complete": True,
            "has_dump": has_dump}


class PredeploySelectionTest(unittest.TestCase):
    def test_young_weekly_and_prod_kept_old_rest_candidates(self):
        entries = [
            predeploy("predeploy-%s-20261217-121203" % PROD[:7], 40),
            predeploy("predeploy-1111111-a", 1),    # young
            predeploy("predeploy-2222222-b", 2),    # young
            predeploy("predeploy-3333333-c", 9),   # newest of its week
            predeploy("predeploy-4444444-d", 10),   # same week, older
            predeploy("predeploy-5555555-e", 17),   # weekly
            predeploy("predeploy-6666666-f", 24),   # weekly
            predeploy("predeploy-7777777-g", 45),   # beyond 4 weeks
            predeploy("predeploy-env-20261022", 50),          # env: untouched
            predeploy("predeploy-8888888-h", 50, has_dump=False),
        ]
        candidates, kept, untouched = ret.select_predeploy_candidates(
            entries, PROD, ROLLBACK, 7, 4, NOW)
        cand = {e["name"] for e in candidates}
        self.assertIn("predeploy-4444444-d", cand)
        self.assertIn("predeploy-7777777-g", cand)
        self.assertNotIn("predeploy-%s-20261217-121203" % PROD[:7], cand)
        self.assertNotIn("predeploy-3333333-c", cand)
        self.assertNotIn("predeploy-5555555-e", cand)
        self.assertNotIn("predeploy-6666666-f", cand)
        self.assertEqual({e["name"] for e in untouched},
                         {"predeploy-env-20261022", "predeploy-8888888-h"})


class ReleaseSelectionTest(unittest.TestCase):
    def test_aligned_on_kept_images_plus_prod_rollback_recent(self):
        def release(s, age_days):
            return {"name": "alcove-main-" + s, "path": "/rel/" + s,
                    "sha": s, "mtime": NOW - timedelta(days=age_days),
                    "size_bytes": 20_000_000, "size_complete": True}
        releases = [release(PROD, 0), release(ROLLBACK, 1)]
        releases += [release(sha(n), n + 1) for n in range(1, 6)]
        releases.append(release(sha(300), 30))   # image kept -> kept
        releases.append(release(sha(301), 31))   # image pruned -> candidate
        releases.append(release(sha(302), 0))    # orphan from today
        candidates, kept = ret.select_release_candidates(
            releases, {PROD, ROLLBACK, sha(300)} | {sha(n) for n in range(1, 6)},
            PROD, ROLLBACK, now=NOW)
        self.assertEqual([r["sha"] for r in candidates], [sha(301)])
        self.assertIn(sha(300), {r["sha"] for r in kept})
        self.assertIn(sha(302), {r["sha"] for r in kept})


class GateTest(unittest.TestCase):
    def test_borg_absent_refuses(self):
        ok, msg = ret.borg_gate(NOW, 36, env={})
        self.assertFalse(ok)
        self.assertIn("refusing", msg)

    def test_borg_stub_fresh_and_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "borg-stub.sh"
            stub.write_text("#!/bin/sh\necho 2026-12-17T04:30:00+01:00\n")
            stub.chmod(0o755)
            ok, _ = ret.borg_gate(NOW, 36, env={"RETENTION_BORG_CMD": str(stub)})
            self.assertTrue(ok)
            stub.write_text("#!/bin/sh\necho 2026-12-10T04:30:00+01:00\n")
            ok, msg = ret.borg_gate(NOW, 36, env={"RETENTION_BORG_CMD": str(stub)})
            self.assertFalse(ok)
            stub.write_text("#!/bin/sh\nexit 2\n")
            ok, _ = ret.borg_gate(NOW, 36, env={"RETENTION_BORG_CMD": str(stub)})
            self.assertFalse(ok)

    def test_daily_backup_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, _ = ret.daily_backup_gate(tmp, NOW)
            self.assertFalse(ok)
            daily = Path(tmp) / "2026-12-17T023353Z"
            daily.mkdir()
            (daily / "alcove.dump").write_bytes(b"dump")
            ok, _ = ret.daily_backup_gate(tmp, datetime.now(timezone.utc))
            self.assertTrue(ok)

    def test_assert_no_protected_aborts(self):
        plan = {"images": {"candidates": [{"sha": PROD}]},
                "releases": {"candidates": []},
                "predeploy": {"candidates": []}}
        with self.assertRaises(RuntimeError):
            ret.assert_no_protected(plan, PROD, ROLLBACK)


class EndToEndFixtureTest(unittest.TestCase):
    """Full main() against tmp dirs + stub docker: dry-run removes
    nothing, --apply without Borg is refused and removes nothing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.releases = root / "releases"
        self.backups = root / "backups"
        self.releases.mkdir()
        self.backups.mkdir()
        for s, age in ((PROD, 0), (ROLLBACK, 1), (sha(400), 40)):
            d = self.releases / ("alcove-main-" + s)
            d.mkdir()
            (d / "file.txt").write_text("x" * 100)
            old = (datetime.now(timezone.utc) - timedelta(days=age)).timestamp()
            os.utime(d, (old, old))
        self.current = root / "current"
        self.current.symlink_to(self.releases / ("alcove-main-" + PROD))
        pre = self.backups / "predeploy-9999999-old"
        pre.mkdir()
        (pre / "alcove.dump").write_bytes(b"x" * 1000)
        old = (datetime.now(timezone.utc) - timedelta(days=60)).timestamp()
        os.utime(pre, (old, old))
        daily = self.backups / "2026-12-17T023353Z"
        daily.mkdir()
        (daily / "alcove.dump").write_bytes(b"dump")
        # Stub docker: image ls emits prod, rollback, one old image.
        rows = []
        for s, created in ((PROD, "2026-12-17 12:15:47 +0100 CET"),
                           (ROLLBACK, "2026-12-17 10:33:26 +0100 CET"),
                           (sha(400), "2026-10-25 00:19:12 +0200 CEST")):
            rows.append(json.dumps({
                "Repository": "ghcr.io/korokira/alcove", "Tag": "sha-" + s,
                "ID": "sha256:" + s + "0" * 24, "CreatedAt": created,
                "Size": "1.35GB", "UniqueSize": "54MB", "Containers": "0"}))
        self.docker_log = root / "docker-calls.log"
        stub = root / "docker-stub.sh"
        stub.write_text(
            "#!/bin/sh\n"
            "echo \"$@\" >> %s\n"
            "if [ \"$1\" = image ] && [ \"$2\" = ls ]; then\n"
            "cat <<'EOF'\n%s\nEOF\n"
            "elif [ \"$1\" = system ]; then\n"
            "echo '{\"Images\": []}'\n"
            "elif [ \"$1\" = builder ]; then\n"
            "printf 'Reclaimable:\\t8.8GB\\nTotal:\\t8.8GB\\n'\n"
            "fi\n" % (self.docker_log, "\n".join(rows)))
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        self.env = {
            "ALCOVE_RELEASES_DIR": str(self.releases),
            "ALCOVE_CURRENT_LINK": str(self.current),
            "BACKUP_DIR": str(self.backups),
            "RETENTION_DOCKER_CMD": str(stub),
            # Only 3 images: keep-recent must not shield the old one
            # in this fixture, age rule still applies to prod/rollback.
            "RETENTION_IMAGE_KEEP_RECENT": "2",
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_removes_nothing(self):
        rc = ret.main([], env=dict(self.env))
        self.assertEqual(rc, 0)
        self.assertTrue((self.backups / "predeploy-9999999-old").exists())
        self.assertTrue(
            (self.releases / ("alcove-main-" + sha(400))).exists())
        calls = self.docker_log.read_text()
        self.assertNotIn("image rm", calls)

    def test_apply_without_confirm_refused(self):
        rc = ret.main(["--apply"], env=dict(self.env))
        self.assertEqual(rc, 2)
        self.assertTrue((self.backups / "predeploy-9999999-old").exists())

    def test_apply_without_borg_refused_nothing_removed(self):
        rc = ret.main(["--apply", "--confirm"], env=dict(self.env))
        self.assertEqual(rc, 3)
        self.assertTrue((self.backups / "predeploy-9999999-old").exists())
        self.assertTrue(
            (self.releases / ("alcove-main-" + sha(400))).exists())
        self.assertNotIn("image rm", self.docker_log.read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
