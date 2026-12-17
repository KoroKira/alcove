#!/usr/bin/env python3
"""Disk retention for Alcove deployment artefacts (images, releases,
predeploy dumps). Dry-run by default: nothing is ever removed without
--apply --confirm, and --apply refuses to run unless a recent Borg
archive is listable and the newest daily backup exists.

Measured on node-01, 2026-12-17 (disk 78%, 201 GiB free of 936 GiB):
  - 39 ghcr.io/korokira/alcove:sha-* images, 1.28-1.35 GB *virtual*
    each but only ~54 MB *unique* each: the layers are almost entirely
    shared, so deleting 30 of them frees ~1.6 GB, not ~40 GB. This
    script therefore reports unique size, never virtual size.
  - 41 release dirs in /srv/alcove/releases, ~800 MB total.
  - 67 predeploy-* dirs in /srv/backups/alcove, 21.6 GB (each deploy
    adds ~665 MiB of dumps), on top of 24 daily backups (14.8 GB)
    already handled by scripts/prune-backups.sh.
  - BuildKit cache 8.8 GB reclaimable. Reported here, never pruned
    here: see docs/RETENTION.md for the recommended cap and rhythm.

Policy (defaults, all overridable by env, see docs/RETENTION.md):
  - Images: keep prod + rollback + the 5 newest sha-* images + every
    sha-* image younger than 14 days (union: the most protective rule
    wins). An image pinned by a container or by a tag this script does
    not manage (alcove:demo, alcove-latex:*, test tags, ...) is never
    a candidate.
  - Predeploy dumps: keep those younger than 7 days, the newest of
    each ISO week over the last 4 weeks, and the prod/rollback ones.
    predeploy-* dirs without alcove.dump or with "env" in the name are
    never touched (same rule as prune-backups.sh).
  - Releases: kept when their image is kept; prod, rollback and the
    5 newest releases are always kept.
  - Never touched, whatever the flags: Docker volumes, .env files,
    landing-pre105, transition/, daily backups, flat legacy dumps
    (those belong to scripts/prune-backups.sh).

Safety gates for --apply, all checked before anything is removed:
  - --confirm is required in addition to --apply;
  - Borg: BORG_REPO must be set and `borg list --last 1` must succeed
    with the newest archive younger than RETENTION_BORG_MAX_AGE_HOURS
    (36). RETENTION_BORG_CMD overrides the check (stub in tests; the
    command must print the newest archive date as ISO 8601 and exit
    0). Note Borg currently excludes /srv/backups/**, so this gate
    proves a fresh system restore point exists, not that the dumps
    themselves are off-host: see docs/RETENTION.md.
  - the newest daily backup dir (20??-* with a non-empty alcove.dump)
    must be younger than 36 h;
  - prod and rollback must not appear among the candidates; if they
    do, everything is aborted (that would mean a bug in selection).

Usage:
  scripts/retention-disk.py                 # dry-run, human report
  scripts/retention-disk.py --json          # dry-run, machine report
  sudo -E scripts/retention-disk.py --apply --confirm

Env: ALCOVE_RELEASES_DIR, ALCOVE_CURRENT_LINK, BACKUP_DIR,
RETENTION_IMAGE_KEEP_RECENT, RETENTION_IMAGE_KEEP_DAYS,
RETENTION_PREDEPLOY_KEEP_DAYS, RETENTION_PREDEPLOY_WEEKLY_WEEKS,
RETENTION_ROLLBACK_SHA, RETENTION_DOCKER_CMD, BORG_REPO,
RETENTION_BORG_CMD, RETENTION_BORG_MAX_AGE_HOURS.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

SHA_RE = re.compile(r"^sha-([0-9a-f]{40})$")
RELEASE_RE = re.compile(r"^alcove-main-([0-9a-f]{40})$")
PREDEPLOY_SHA_RE = re.compile(r"^predeploy-([0-9a-f]{7,40})(?:-|$)")
DAILY_RE = re.compile(r"^20\d\d-\d\d-\d\dT\d{6}Z$")
IMAGE_REPO = "ghcr.io/korokira/alcove"
# Tags this script may remove along with their image. Anything else
# pinning the same image ID makes the image untouchable.
MANAGED_TAG_RES = [
    re.compile(r"^ghcr\.io/korokira/alcove:sha-[0-9a-f]{40}$"),
    re.compile(r"^alcove:demo-.+"),
    re.compile(r"^alcove:sha-[0-9a-f]{7,40}$"),
]
# Names that must never be removed, defence in depth on top of the
# pattern matching above.
NEVER_TOUCH_SUBSTRINGS = ("landing-pre105", "transition", ".env")


def is_managed_tag(ref):
    return any(rx.match(ref) for rx in MANAGED_TAG_RES)


def parse_size(text):
    """Docker human size ('1.35GB', '56.88MB', '2.565kB', '0B') -> bytes."""
    m = re.match(r"^([\d.]+)\s*([kKMGT]?B)$", (text or "").strip())
    if not m:
        return 0
    mult = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000**2,
            "GB": 1000**3, "TB": 1000**4}
    return int(float(m.group(1)) * mult[m.group(2)])


def human(nbytes):
    if nbytes is None:
        return "?"
    for unit, div in (("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if abs(nbytes) >= div:
            return "%.2f %s" % (nbytes / div, unit)
    return "%d B" % nbytes


def parse_docker_time(text):
    # '2026-12-17 12:15:47 +0100 CET' (drop the trailing tz abbrev)
    return datetime.strptime(text.strip().rsplit(" ", 1)[0],
                             "%Y-%m-%d %H:%M:%S %z")


# ---------------------------------------------------------------- selection

def select_image_candidates(images, prod_sha, rollback_sha, keep_recent,
                            keep_days, now):
    """images: list of dicts {id, sha, tags, created, unique_bytes,
    containers}. Returns (candidates, kept) where kept items carry a
    'reason'. Pure function, unit-tested."""
    ordered = sorted(images, key=lambda im: im["created"], reverse=True)
    recent_ids = {im["id"] for im in ordered[:keep_recent]}
    candidates, kept = [], []
    for im in ordered:
        reason = None
        if im["sha"] == prod_sha:
            reason = "prod"
        elif rollback_sha and im["sha"] == rollback_sha:
            reason = "rollback"
        elif im["containers"] > 0:
            reason = "used by %d container(s)" % im["containers"]
        elif any(not is_managed_tag(t) for t in im["tags"]):
            reason = "pinned by unmanaged tag"
        elif im["id"] in recent_ids:
            reason = "among %d newest" % keep_recent
        elif now - im["created"] < timedelta(days=keep_days):
            reason = "younger than %d days" % keep_days
        if reason:
            kept.append(dict(im, reason=reason))
        else:
            candidates.append(im)
    return candidates, kept


def select_predeploy_candidates(entries, prod_sha, rollback_sha,
                                keep_days, weekly_weeks, now):
    """entries: dicts {name, path, mtime, size_bytes, has_dump}.
    Only dirs with alcove.dump and no 'env' in the name are eligible;
    everything else is reported as untouched, never a candidate."""
    eligible, untouched = [], []
    for e in entries:
        if e["has_dump"] and "env" not in e["name"]:
            eligible.append(e)
        else:
            untouched.append(e)
    ordered = sorted(eligible, key=lambda e: e["mtime"], reverse=True)
    # Newest entry of each ISO week, for weeks starting within the
    # last `weekly_weeks` weeks.
    weekly_keep = set()
    seen_weeks = set()
    horizon = now - timedelta(weeks=weekly_weeks)
    for e in ordered:
        iso = e["mtime"].isocalendar()[:2]
        if iso not in seen_weeks and e["mtime"] >= horizon:
            seen_weeks.add(iso)
            weekly_keep.add(e["path"])
    protected_shas = {s[:7] for s in (prod_sha, rollback_sha) if s}
    candidates, kept = [], []
    for e in ordered:
        m = PREDEPLOY_SHA_RE.match(e["name"])
        reason = None
        if m and m.group(1)[:7] in protected_shas:
            reason = "prod/rollback predeploy"
        elif now - e["mtime"] < timedelta(days=keep_days):
            reason = "younger than %d days" % keep_days
        elif e["path"] in weekly_keep:
            reason = "newest of its week (4-week window)"
        if reason:
            kept.append(dict(e, reason=reason))
        else:
            candidates.append(e)
    return candidates, kept, untouched


def select_release_candidates(releases, kept_image_shas, prod_sha,
                              rollback_sha, keep_recent=5, keep_days=14,
                              now=None):
    """releases: dicts {name, path, sha, mtime, size_bytes}. Kept when
    the matching image is kept, plus prod/rollback/newest-5 and any
    release younger than keep_days (an orphan release from a deploy
    today, image already gone, must not be swept the same day)."""
    ordered = sorted(releases, key=lambda r: r["mtime"], reverse=True)
    recent_paths = {r["path"] for r in ordered[:keep_recent]}
    candidates, kept = [], []
    for r in ordered:
        reason = None
        if r["sha"] == prod_sha:
            reason = "prod (current)"
        elif rollback_sha and r["sha"] == rollback_sha:
            reason = "rollback"
        elif r["sha"] in kept_image_shas:
            reason = "image kept"
        elif r["path"] in recent_paths:
            reason = "among %d newest releases" % keep_recent
        elif now is not None and now - r["mtime"] < timedelta(days=keep_days):
            reason = "younger than %d days" % keep_days
        if reason:
            kept.append(dict(r, reason=reason))
        else:
            candidates.append(r)
    return candidates, kept


def assert_no_protected(plan, prod_sha, rollback_sha):
    """Abort-everything check: prod/rollback must never be candidates."""
    protected = {s for s in (prod_sha, rollback_sha) if s}
    bad = []
    for im in plan["images"]["candidates"]:
        if im["sha"] in protected:
            bad.append("image " + im["sha"])
    for r in plan["releases"]["candidates"]:
        if r["sha"] in protected:
            bad.append("release " + r["name"])
    for e in plan["predeploy"]["candidates"]:
        m = PREDEPLOY_SHA_RE.match(e["name"])
        if m and any(m.group(1) == s[:len(m.group(1))] for s in protected):
            bad.append("predeploy " + e["name"])
    if bad:
        raise RuntimeError(
            "REFUSING: protected artefact(s) in candidates: " + ", ".join(bad))


# ---------------------------------------------------------------- gates

def borg_gate(now, max_age_hours, env=None, runner=subprocess.run):
    """Returns (ok, message). Apply is refused unless a Borg archive
    younger than max_age_hours is listable."""
    env = os.environ if env is None else env
    cmd = env.get("RETENTION_BORG_CMD")
    if cmd:
        argv = [cmd]
    elif env.get("BORG_REPO"):
        argv = ["borg", "list", "--last", "1",
                "--format", "{time:%Y-%m-%dT%H:%M:%S}{NL}",
                env["BORG_REPO"]]
    else:
        return False, ("BORG_REPO is not set and RETENTION_BORG_CMD is "
                       "unset: cannot verify a Borg archive, refusing")
    try:
        out = runner(argv, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "Borg check failed to run (%s), refusing" % exc
    if out.returncode != 0:
        return False, ("Borg list failed (rc=%d): %s"
                       % (out.returncode, (out.stderr or "").strip()[:200]))
    lines = [ln.strip() for ln in (out.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return False, "Borg repository lists no archive, refusing"
    try:
        newest = datetime.fromisoformat(lines[-1].replace("Z", "+00:00"))
    except ValueError:
        return False, "Unparseable Borg archive date %r, refusing" % lines[-1]
    if newest.tzinfo is None:
        newest = newest.replace(tzinfo=timezone.utc).astimezone()
    age = now - newest
    if age > timedelta(hours=max_age_hours):
        return False, ("Newest Borg archive is %s old (> %dh), refusing"
                       % (age, max_age_hours))
    return True, "Borg archive listable, newest %s (%s ago)" % (newest, age)


def daily_backup_gate(backup_dir, now, max_age_hours=36):
    """Newest daily backup dir with a non-empty alcove.dump, fresh."""
    newest = None
    try:
        names = os.listdir(backup_dir)
    except OSError as exc:
        return False, "Cannot list %s (%s), refusing" % (backup_dir, exc)
    for name in names:
        if not DAILY_RE.match(name):
            continue
        dump = os.path.join(backup_dir, name, "alcove.dump")
        try:
            if os.path.getsize(dump) > 0:
                mtime = datetime.fromtimestamp(
                    os.path.getmtime(os.path.join(backup_dir, name)),
                    tz=timezone.utc)
                if newest is None or mtime > newest[1]:
                    newest = (name, mtime)
        except OSError:
            continue
    if newest is None:
        return False, "No daily backup with alcove.dump in %s, refusing" % backup_dir
    age = now - newest[1]
    if age > timedelta(hours=max_age_hours):
        return False, ("Newest daily backup %s is %s old (> %dh), refusing"
                       % (newest[0], age, max_age_hours))
    return True, "Daily backup %s fresh (%s ago)" % (newest[0], age)


# ---------------------------------------------------------------- gathering

def docker_json_lines(docker_cmd, argv):
    out = subprocess.run([docker_cmd] + argv, capture_output=True,
                         text=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError("docker %s failed: %s"
                           % (" ".join(argv), (out.stderr or "")[:200]))
    return [json.loads(ln) for ln in out.stdout.splitlines() if ln.strip()]


def gather_images(docker_cmd):
    rows = docker_json_lines(
        docker_cmd, ["image", "ls", "--no-trunc", "--format", "{{json .}}"])
    by_id = {}
    for row in rows:
        ref = "%s:%s" % (row.get("Repository", ""), row.get("Tag", ""))
        entry = by_id.setdefault(row["ID"], {
            "id": row["ID"], "tags": [], "sha": None,
            "created": parse_docker_time(row["CreatedAt"]),
            "unique_bytes": parse_size(row.get("UniqueSize", "0B")),
            "size_bytes": parse_size(row.get("Size", "0B")),
            "containers": int(row.get("Containers") or 0),
        })
        if "<none>" not in ref:
            entry["tags"].append(ref)
        if row.get("Repository") == IMAGE_REPO:
            m = SHA_RE.match(row.get("Tag", ""))
            if m:
                entry["sha"] = m.group(1)
    # `docker image ls` reports UniqueSize as N/A; the real unique
    # (non-shared) size only exists in `docker system df -v`.
    try:
        out = subprocess.run(
            [docker_cmd, "system", "df", "-v", "--format", "{{json .}}"],
            capture_output=True, text=True, timeout=300)
        if out.returncode == 0:
            for row in json.loads(out.stdout).get("Images", []):
                entry = by_id.get(row.get("ID"))
                if entry is not None:
                    entry["unique_bytes"] = parse_size(
                        row.get("UniqueSize", "0B"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return [e for e in by_id.values() if e["sha"]]


def dir_size(path):
    total, complete = 0, True
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                complete = False
    return total, complete


def gather_releases(releases_dir, current_link):
    prod_sha = None
    try:
        target = os.path.basename(os.path.realpath(current_link))
        m = RELEASE_RE.match(target)
        if m:
            prod_sha = m.group(1)
    except OSError:
        pass
    releases = []
    for name in sorted(os.listdir(releases_dir)):
        m = RELEASE_RE.match(name)
        path = os.path.join(releases_dir, name)
        if not m or not os.path.isdir(path) or os.path.islink(path):
            continue
        size, complete = dir_size(path)
        releases.append({
            "name": name, "path": path, "sha": m.group(1),
            "mtime": datetime.fromtimestamp(os.path.getmtime(path),
                                            tz=timezone.utc),
            "size_bytes": size, "size_complete": complete,
        })
    return releases, prod_sha


def gather_predeploy(backup_dir):
    entries = []
    for name in sorted(os.listdir(backup_dir)):
        if not name.startswith("predeploy-"):
            continue
        path = os.path.join(backup_dir, name)
        if os.path.islink(path):
            continue
        if not os.path.isdir(path):
            # Plain file (e.g. predeploy-env-* snapshot): reported as
            # untouched, never a candidate.
            entries.append({
                "name": name, "path": path,
                "mtime": datetime.fromtimestamp(os.path.getmtime(path),
                                                tz=timezone.utc),
                "size_bytes": os.path.getsize(path), "size_complete": True,
                "has_dump": False,
            })
            continue
        size, complete = dir_size(path)
        entries.append({
            "name": name, "path": path,
            "mtime": datetime.fromtimestamp(os.path.getmtime(path),
                                            tz=timezone.utc),
            "size_bytes": size, "size_complete": complete,
            "has_dump": os.path.isfile(os.path.join(path, "alcove.dump")),
        })
    return entries


def gather_build_cache(docker_cmd):
    try:
        out = subprocess.run([docker_cmd, "builder", "du"],
                             capture_output=True, text=True, timeout=300)
        if out.returncode != 0:
            return None
        info = {}
        for line in out.stdout.splitlines():
            for key in ("Reclaimable", "Total"):
                if line.startswith(key + ":"):
                    info[key.lower()] = line.split(":", 1)[1].strip()
        return info or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def build_plan(cfg, now):
    images = gather_images(cfg["docker_cmd"])
    releases, prod_sha = gather_releases(cfg["releases_dir"],
                                         cfg["current_link"])
    if not prod_sha:
        raise RuntimeError("Cannot determine prod sha from %s; refusing "
                           "to plan anything" % cfg["current_link"])
    rollback_sha = cfg["rollback_sha"]
    if not rollback_sha:
        others = [r for r in sorted(releases, key=lambda r: r["mtime"],
                                    reverse=True) if r["sha"] != prod_sha]
        rollback_sha = others[0]["sha"] if others else None
    img_cand, img_kept = select_image_candidates(
        images, prod_sha, rollback_sha, cfg["image_keep_recent"],
        cfg["image_keep_days"], now)
    kept_image_shas = {im["sha"] for im in img_kept}
    rel_cand, rel_kept = select_release_candidates(
        releases, kept_image_shas, prod_sha, rollback_sha,
        keep_days=cfg["image_keep_days"], now=now)
    pre_cand, pre_kept, pre_untouched = select_predeploy_candidates(
        gather_predeploy(cfg["backup_dir"]), prod_sha, rollback_sha,
        cfg["predeploy_keep_days"], cfg["predeploy_weekly_weeks"], now)
    plan = {
        "prod_sha": prod_sha, "rollback_sha": rollback_sha,
        "images": {"candidates": img_cand, "kept": img_kept},
        "releases": {"candidates": rel_cand, "kept": rel_kept},
        "predeploy": {"candidates": pre_cand, "kept": pre_kept,
                      "untouched": pre_untouched},
        "build_cache": gather_build_cache(cfg["docker_cmd"]),
    }
    assert_no_protected(plan, prod_sha, rollback_sha)
    return plan


# ---------------------------------------------------------------- apply

def apply_plan(plan, cfg):
    """Remove candidates. Callers must have passed every gate first."""
    removed = []
    for im in plan["images"]["candidates"]:
        tags = [t for t in im["tags"] if is_managed_tag(t)]
        if any(s in t for t in tags for s in NEVER_TOUCH_SUBSTRINGS):
            raise RuntimeError("Refusing suspicious tag in %r" % tags)
        out = subprocess.run([cfg["docker_cmd"], "image", "rm"] + tags,
                             capture_output=True, text=True, timeout=600)
        if out.returncode != 0:
            raise RuntimeError("docker image rm %s failed: %s"
                               % (tags, (out.stderr or "")[:300]))
        removed.append("image " + ", ".join(tags))
    for section, root in (("releases", cfg["releases_dir"]),
                          ("predeploy", cfg["backup_dir"])):
        for entry in plan[section]["candidates"]:
            path = entry["path"]
            if os.path.dirname(os.path.abspath(path)) != os.path.abspath(root):
                raise RuntimeError("Refusing path outside %s: %s" % (root, path))
            if any(s in entry["name"] for s in NEVER_TOUCH_SUBSTRINGS):
                raise RuntimeError("Refusing protected name: %s" % entry["name"])
            if os.path.islink(path) or not os.path.isdir(path):
                raise RuntimeError("Refusing non-directory: %s" % path)
            shutil.rmtree(path)
            removed.append(path)
    return removed


# ---------------------------------------------------------------- report

def plan_totals(plan):
    return {
        "images_unique_bytes": sum(
            im["unique_bytes"] for im in plan["images"]["candidates"]),
        "releases_bytes": sum(
            r["size_bytes"] for r in plan["releases"]["candidates"]),
        "predeploy_bytes": sum(
            e["size_bytes"] for e in plan["predeploy"]["candidates"]),
    }


def print_report(plan, cfg, now, apply_mode):
    totals = plan_totals(plan)
    print("Alcove disk retention — %s (%s)"
          % ("APPLY" if apply_mode else "DRY-RUN, nothing removed",
             now.isoformat(timespec="seconds")))
    print("prod %s  rollback %s" % (plan["prod_sha"][:7],
                                    (plan["rollback_sha"] or "?")[:7]))
    print("policy: images keep prod+rollback+%d newest+<%dd; predeploy "
          "keep <%dd + newest/week x %d weeks + prod/rollback; releases "
          "aligned on kept images"
          % (cfg["image_keep_recent"], cfg["image_keep_days"],
             cfg["predeploy_keep_days"], cfg["predeploy_weekly_weeks"]))
    print()
    print("IMAGES sha-* : %d kept, %d candidates, %s unique reclaimable "
          "(virtual size is shared layers, not reclaimable)"
          % (len(plan["images"]["kept"]), len(plan["images"]["candidates"]),
             human(totals["images_unique_bytes"])))
    for im in plan["images"]["candidates"]:
        print("  candidate sha-%s created %s unique %s tags %s"
              % (im["sha"][:7], im["created"].date(),
                 human(im["unique_bytes"]), ", ".join(sorted(im["tags"]))))
    for im in plan["images"]["kept"]:
        print("  keep      sha-%s created %s unique %s (%s)"
              % (im["sha"][:7], im["created"].date(),
                 human(im["unique_bytes"]), im["reason"]))
    print()
    print("RELEASES: %d kept, %d candidates, %s reclaimable"
          % (len(plan["releases"]["kept"]),
             len(plan["releases"]["candidates"]),
             human(totals["releases_bytes"])))
    for r in plan["releases"]["candidates"]:
        print("  candidate %s mtime %s %s"
              % (r["name"], r["mtime"].date(), human(r["size_bytes"])))
    print()
    print("PREDEPLOY DUMPS: %d kept, %d candidates, %s reclaimable, "
          "%d untouched (no dump / env snapshot)"
          % (len(plan["predeploy"]["kept"]),
             len(plan["predeploy"]["candidates"]),
             human(totals["predeploy_bytes"]),
             len(plan["predeploy"]["untouched"])))
    for e in plan["predeploy"]["candidates"]:
        print("  candidate %s mtime %s %s"
              % (e["name"], e["mtime"].date(), human(e["size_bytes"])))
    for e in plan["predeploy"]["kept"]:
        print("  keep      %s mtime %s %s (%s)"
              % (e["name"], e["mtime"].date(), human(e["size_bytes"]),
                 e["reason"]))
    print()
    if plan["build_cache"]:
        print("BUILD CACHE (reported only, never pruned here): total %s, "
              "reclaimable %s — see docs/RETENTION.md"
              % (plan["build_cache"].get("total", "?"),
                 plan["build_cache"].get("reclaimable", "?")))
    total = sum(totals.values())
    print("TOTAL reclaimable by this plan: %s" % human(total))
    if not apply_mode:
        print("Dry-run only. To apply after validating the policy: "
              "--apply --confirm (Borg + daily-backup gates enforced).")


def jsonable(plan):
    def clean(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, dict):
            return {k: clean(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [clean(v) for v in obj]
        return obj
    out = clean(plan)
    out["totals"] = plan_totals(plan)
    return out


def load_cfg(env):
    def env_int(name, default, minimum):
        value = int(env.get(name, default))
        if value < minimum:
            raise ValueError("%s must be >= %d" % (name, minimum))
        return value
    return {
        "releases_dir": env.get("ALCOVE_RELEASES_DIR", "/srv/alcove/releases"),
        "current_link": env.get("ALCOVE_CURRENT_LINK", "/srv/alcove/current"),
        "backup_dir": env.get("BACKUP_DIR", "/srv/backups/alcove"),
        "image_keep_recent": env_int("RETENTION_IMAGE_KEEP_RECENT", 5, 1),
        "image_keep_days": env_int("RETENTION_IMAGE_KEEP_DAYS", 14, 1),
        "predeploy_keep_days": env_int("RETENTION_PREDEPLOY_KEEP_DAYS", 7, 1),
        "predeploy_weekly_weeks": env_int(
            "RETENTION_PREDEPLOY_WEEKLY_WEEKS", 4, 0),
        "rollback_sha": env.get("RETENTION_ROLLBACK_SHA") or None,
        "docker_cmd": env.get("RETENTION_DOCKER_CMD", "docker"),
        "borg_max_age_hours": env_int("RETENTION_BORG_MAX_AGE_HOURS", 36, 1),
    }


def main(argv=None, env=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true",
                        help="actually remove candidates (default: dry-run)")
    parser.add_argument("--confirm", action="store_true",
                        help="required together with --apply")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable dry-run report")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env
    if args.apply and not args.confirm:
        print("Refusing --apply without --confirm", file=sys.stderr)
        return 2
    try:
        cfg = load_cfg(env)
    except ValueError as exc:
        print("Bad configuration: %s" % exc, file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    try:
        plan = build_plan(cfg, now)
    except (RuntimeError, OSError) as exc:
        print("Cannot build retention plan: %s" % exc, file=sys.stderr)
        return 1
    if args.json and not args.apply:
        print(json.dumps(jsonable(plan), indent=2, sort_keys=True))
        return 0
    print_report(plan, cfg, now, args.apply)
    if not args.apply:
        return 0
    for gate_name, (ok, message) in (
            ("borg", borg_gate(now, cfg["borg_max_age_hours"], env=env)),
            ("daily-backup", daily_backup_gate(cfg["backup_dir"], now))):
        print("gate %s: %s" % (gate_name, message))
        if not ok:
            print("APPLY REFUSED, nothing removed.", file=sys.stderr)
            return 3
    assert_no_protected(plan, plan["prod_sha"], plan["rollback_sha"])
    removed = apply_plan(plan, cfg)
    for item in removed:
        print("removed %s" % item)
    print("Apply complete: %d item(s), %s reclaimed (estimated)"
          % (len(removed), human(sum(plan_totals(plan).values()))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
