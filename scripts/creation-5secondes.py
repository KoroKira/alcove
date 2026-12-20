#!/usr/bin/env python3
"""Test 5 secondes des gestes de création (issue #344), Playwright.

« Crée une page pour dessiner » depuis trois points d'entrée, en comptant
les gestes (clic / tap / raccourci = 1 geste) et en échouant (exit 1) si
un parcours dépasse 2 gestes, passe par un choix de template, ou
n'aboutit pas à une page de dessin vierge prête à dessiner :

  1. dashboard desktop -> bouton « Page de dessin vierge »
  2. document ouvert   -> crayon de la sidebar (section Fichiers)
  3. mobile 390 px     -> « Dessiner » de la barre du bas

Chaque étape est capturée (--shots) et le rapport JSON (--report) note
gestes, temps entrée-visible -> page prête, et libellé vu par
l'utilisateur. Aucune instrumentation produit : ce script mesure de
l'extérieur, il n'ajoute aucun tracking dans Alcove (le funnel local
opt-in de #344 reste à cadrer séparément, sujet privacy).

Setup (instance dev isolée, données dummy uniquement — jamais la prod) :

    docker build -t alcove-creation344:dev .
    # compose : postgres + redis + pad avec PAD_DEV_MODE=true
    # (auto-login local@localhost), pad publié sur 127.0.0.1:18194
    pip install playwright && playwright install chromium
    ALCOVE_BASE_URL=http://127.0.0.1:18194 \\
        python3 scripts/creation-5secondes.py --shots /tmp/c344-shots \\
            --report /tmp/c344-report.json

Le script sème un document « C344 Document source », puis supprime
(soft-delete) les pads qu'il a créés. PLAYWRIGHT_CHROMIUM peut pointer
un exécutable Chromium si le téléchargement Playwright est indisponible.
"""

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.request

BASE = os.environ.get("ALCOVE_BASE_URL", "http://127.0.0.1:18194").rstrip("/")
MAX_GESTURES = 2

# Visible dialogs that would mean "a template choice was imposed".
TEMPLATE_DIALOG_JS = """() => {
  const vis = el => { const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden'
      && st.display !== 'none'; };
  return [...document.querySelectorAll('[role="dialog"]')].filter(vis)
    .map(d => (d.innerText || '').replace(/\\s+/g, ' ').slice(0, 160))
    .filter(t => /modèle|template/i.test(t));
}"""

CANVAS_STATE_JS = """() => {
  const rename = document.querySelector('.canvas-empty__rename input');
  return {
    renameValue: rename ? rename.value : null,
    renameFocused: rename ? document.activeElement === rename : false,
    hOverflow: document.documentElement.scrollWidth
      - document.documentElement.clientWidth,
  };
}"""


class Api:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            BASE + path, data=data, method=method,
            headers={"Content-Type": "application/json", "Origin": BASE})
        with self.opener.open(request) as resp:
            raw = resp.read().decode()
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, {}


def seed(api):
    api.req("GET", "/")  # dev-mode auto-login cookie
    _, pads = api.req("GET", "/api/v1/pads")
    for pad in pads:
        if pad["display_name"].startswith("C344"):
            api.req("DELETE", f"/api/pad/{pad['id']}")
    _, doc = api.req("POST", "/api/pad/new", {
        "pad_type": "document", "display_name": "C344 Document source",
        "content": "# C344 Document source\n\nPoint de départ du test.\n"})
    return doc["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", default=None, help="screenshot directory")
    parser.add_argument("--report", default=None, help="JSON report path")
    args = parser.parse_args()
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)

    from playwright.sync_api import sync_playwright

    api = Api()
    doc_id = seed(api)
    results = []
    created = []
    shot_n = 0

    def check(name, ok, detail=""):
        results.append({"step": name, "ok": bool(ok), "detail": str(detail)})
        print(f"{'PASS' if ok else 'FAIL'}  {name}"
              + (f" — {detail}" if detail else ""))
        return ok

    with sync_playwright() as pw:
        launch = {"args": ["--no-sandbox"]}
        exe = os.environ.get("PLAYWRIGHT_CHROMIUM")
        if exe:
            launch["executable_path"] = exe
        browser = pw.chromium.launch(**launch)

        def session(width, height, mobile=False):
            ctx = browser.new_context(
                viewport={"width": width, "height": height},
                locale="fr-FR", is_mobile=mobile, has_touch=mobile)
            ctx.add_init_script(
                "localStorage.setItem('alcove_onboarded', '1');"
                "localStorage.setItem('i18nextLng', 'fr');"
                "localStorage.setItem('pad-ws-lang', 'fr')")
            page = ctx.new_page()
            page.set_default_timeout(20000)
            page.on("pageerror",
                    lambda e: check("pageerror", False, str(e)[:200]))
            page.goto(BASE + "/api/auth/login",
                      wait_until="domcontentloaded")
            page.wait_for_timeout(3500)
            return ctx, page

        def shot(page, label):
            nonlocal shot_n
            if not args.shots:
                return
            shot_n += 1
            page.screenshot(
                path=os.path.join(args.shots, f"{shot_n:02d}-{label}.png"))

        def run_entry(name, page, entry, gesture):
            """One entry point: count gestures until the drawing page."""
            entry.wait_for(state="visible")
            label = entry.evaluate(
                "e => (e.getAttribute('aria-label') || e.innerText || '')"
                ".trim().replace(/\\s+/g, ' ')")
            visible_text = entry.evaluate(
                "e => (e.innerText || '').trim().replace(/\\s+/g, ' ')")
            shot(page, f"{name}-entree")
            check(f"{name}: entrée visible", True,
                  f"libellé={label!r} texte visible={visible_text!r}")
            _, before = api.req("GET", "/api/v1/pads")
            known = {p["id"] for p in before}
            t0 = time.time()
            gestures = gesture()
            # No template choice may appear on the way.
            templates = page.evaluate(TEMPLATE_DIALOG_JS)
            check(f"{name}: aucun choix de template imposé",
                  not templates, templates)
            page.locator(".canvas-empty__rename input").wait_for(
                state="visible", timeout=15000)
            elapsed = time.time() - t0
            shot(page, f"{name}-page-dessin")
            state = page.evaluate(CANVAS_STATE_JS)
            check(f"{name}: page de dessin en ≤ {MAX_GESTURES} gestes",
                  gestures <= MAX_GESTURES,
                  f"{gestures} geste(s), {elapsed:.1f} s entrée->prête")
            check(f"{name}: nom présélectionné pour renommer",
                  state["renameValue"] == "Page de dessin"
                  and state["renameFocused"], state)
            check(f"{name}: pas de débordement horizontal",
                  state["hOverflow"] <= 0, state["hOverflow"])
            pad = {}
            for _ in range(20):
                _, pads = api.req("GET", "/api/v1/pads")
                new = [p for p in pads if p["id"] not in known]
                if new:
                    pad = new[0]
                    break
                page.wait_for_timeout(500)
            pad_id = pad.get("id", "")
            check(f"{name}: pad créé de type page de dessin",
                  pad.get("pad_type") == "canvas", pad.get("pad_type"))
            created.append(pad_id)
            return {"entry": name, "gestures": gestures,
                    "seconds": round(elapsed, 2), "label": label,
                    "visible_text": visible_text, "pad_id": pad_id}

        entries = []

        # ── 1. Dashboard desktop ─────────────────────────────────────
        ctx, page = session(1440, 900)
        entry = page.locator(
            ".dashboard__actions button",
            has_text="Page de dessin vierge").first
        entries.append(run_entry("dashboard", page, entry,
                                 lambda: (entry.click(), 1)[1]))
        ctx.close()

        # ── 2. Document ouvert ───────────────────────────────────────
        ctx, page = session(1440, 900)
        page.goto(f"{BASE}/pad/{doc_id}", wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        # The dashboard overlay may still cover the document: closing it
        # is setup (reaching the "document ouvert" state), not a gesture
        # of the measured path.
        close = page.locator(".dashboard__close").first
        if close.count() and close.is_visible():
            close.click()
            page.wait_for_timeout(1200)
        page.locator(".monaco-editor").first.wait_for(
            state="visible", timeout=15000)
        entry = page.locator(
            ".pad-sidebar__section-actions "
            "button[aria-label='Page de dessin vierge']").first
        entries.append(run_entry("document-ouvert", page, entry,
                                 lambda: (entry.click(), 1)[1]))
        ctx.close()

        # ── 3. Mobile 390 px ─────────────────────────────────────────
        ctx, page = session(390, 844, mobile=True)
        entry = page.locator(".mobile-bottom-nav__draw").first
        entries.append(run_entry("mobile-390", page, entry,
                                 lambda: (entry.tap(), 1)[1]))
        ctx.close()

        browser.close()

    # Leave the dummy instance as found.
    for pad_id in created + [doc_id]:
        api.req("DELETE", f"/api/pad/{pad_id}")

    failed = [r for r in results if not r["ok"]]
    report = {"base": BASE, "entries": entries, "checks": results,
              "ok": not failed}
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    print(json.dumps(entries, ensure_ascii=False, indent=2))
    print(f"{len(results) - len(failed)}/{len(results)} checks OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
