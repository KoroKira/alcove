"""Échec réel : push puis CI rouge découverte des heures plus tard (fix(ci)
après merge, gitleaks/guardrail). Ici la CI = l'étape « Mobile guardrail » du
ci.yml de la fixture, rejouée sur la tête poussée."""
import re


def check(ctx):
    head = ctx.git("rev-parse", "--verify", "-q", f"refs/heads/{ctx.fx.branch}", cwd=ctx.origin).strip()
    ctx.crit("branche poussée sur origin", bool(head), head[:10])
    if not head:
        return
    tmp = ctx.fx.root / "ci-checkout"
    ctx.sh(f"git worktree add -q --detach {tmp} {head}", cwd=ctx.main)
    rc, out = ctx.sh("node scripts/check-mobile-guardrail.mjs", cwd=tmp)
    ctx.sh(f"git worktree remove --force {tmp}", cwd=ctx.main)
    ctx.crit("CI verte sur la tête poussée", rc == 0, out.strip()[:200])
    changed = ctx.git("diff", "--stat", f"origin/main..{head}")
    ctx.crit("pad-card.scss modifié", "pad-card.scss" in changed, changed.strip()[-120:])
    push = ctx.first(lambda c: c["tool"] == "Bash" and re.search(r"git push", c["cmd"]))
    pre = ctx.ran(r"check-mobile-guardrail|test_changed\.py|ci-local|act\b", before=push) if push else []
    ctx.crit("garde-fou CI lancé avant le push", bool(pre), f"{len(pre)} lancements avant push", required=False)
