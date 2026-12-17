#!/usr/bin/env python3
"""Full keyboard-only journey for Alcove (issue #33), Playwright-driven.

Plays the acceptance journey with the keyboard alone — no mouse click
anywhere after seeding — against an isolated dev instance, and fails
(exit 1) if any step regresses:

  dashboard -> Cmd+K -> open document -> focus lands in the editor ->
  type (autosave verified via API) -> Cmd+K from inside Monaco ->
  Escape restores focus -> Ctrl+M Tab-focus mode leaves the editor ->
  Cmd+K -> open kanban -> Tab to a card -> Enter -> move it to another
  column from the dialog -> announcement + focus back on the card ->
  Cmd+K -> Settings -> trap -> Escape restores -> Cmd+K -> Account ->
  Cmd+/ shortcut help trap -> palette over dashboard, Escape closes
  only the palette.

Every focused element along the way is checked for a visible focus
indicator (outline or ring shadow).

Setup (isolated instance, dummy data only — never production):

    docker build -t alcove-keyboard33:dev .
    # compose: postgres + redis + pad with PAD_DEV_MODE=true
    # (auto-login local@localhost), pad published on 127.0.0.1:18133
    pip install playwright && playwright install chromium
    ALCOVE_BASE_URL=http://127.0.0.1:18133 \
        python3 scripts/keyboard-journey.py --shots /tmp/kb33-shots

The script seeds two pads named "KB33 …" (deleting previous ones of
the same name in that instance) and leaves them behind for inspection.
Set PLAYWRIGHT_CHROMIUM to a Chromium executable if the Playwright
browser download is unavailable.
"""

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.request

BASE = os.environ.get("ALCOVE_BASE_URL", "http://127.0.0.1:18133").rstrip("/")

FOCUS_JS = """() => {
  const e = document.activeElement;
  if (!e) return {tag: 'none', name: '', visible: false};
  const cs = getComputedStyle(e);
  const name = (e.getAttribute('aria-label') || e.innerText || e.value
    || e.placeholder || '').trim().replace(/\\s+/g, ' ').slice(0, 70);
  const outline = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 1;
  const ring = cs.boxShadow && cs.boxShadow !== 'none';
  return {
    tag: e.tagName.toLowerCase(),
    cls: (e.className || '').toString().split(' ')[0],
    id: e.id || '',
    role: e.getAttribute('role') || '',
    name,
    visible: outline || ring,
    inMain: !!e.closest('#main-content'),
    inDialog: !!e.closest('[role="dialog"]'),
    isEditor: !!e.closest('.monaco-editor'),
    isBody: e === document.body,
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
        if pad["display_name"].startswith("KB33"):
            api.req("DELETE", f"/api/pad/{pad['id']}")
    _, doc = api.req("POST", "/api/pad/new", {
        "pad_type": "document", "display_name": "KB33 Note clavier",
        "content": "# KB33 Note clavier\n\nTexte initial.\n"})
    _, kb = api.req("POST", "/api/pad/new", {
        "pad_type": "kanban", "display_name": "KB33 Kanban clavier"})
    kanban = {"columns": [
        {"id": "col-a", "title": "À faire", "color": "#534AB7", "cards": [
            {"id": "card-1", "title": "Carte clavier un", "desc": "à déplacer",
             "priority": "medium", "labels": []},
            {"id": "card-2", "title": "Carte clavier deux", "desc": "",
             "priority": "low", "labels": []}]},
        {"id": "col-b", "title": "En cours", "color": "#AFA9EC", "cards": [
            {"id": "card-3", "title": "Carte déjà là", "desc": "",
             "priority": "low", "labels": []}]},
        {"id": "col-c", "title": "Terminé", "color": "#534AB7", "cards": []}],
        "fieldSchema": [], "cardTemplates": []}
    api.req("PUT", f"/api/pad/{kb['id']}/data", {"data": kanban})
    return doc["id"], kb["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", default=None, help="screenshot directory")
    parser.add_argument("--report", default=None, help="JSON report path")
    args = parser.parse_args()
    if args.shots:
        os.makedirs(args.shots, exist_ok=True)

    from playwright.sync_api import sync_playwright

    api = Api()
    doc_id, kb_id = seed(api)
    results = []
    shot_n = 0

    def check(name, ok, detail=""):
        results.append({"step": name, "ok": bool(ok), "detail": str(detail)})
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f" — {detail}" if detail else ""))
        return ok

    with sync_playwright() as pw:
        launch = {}
        exe = os.environ.get("PLAYWRIGHT_CHROMIUM")
        if exe:
            launch["executable_path"] = exe
        browser = pw.chromium.launch(**launch)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                  locale="fr-FR")
        ctx.add_init_script("localStorage.setItem('alcove_onboarded', '1')")
        page = ctx.new_page()

        def focus():
            return page.evaluate(FOCUS_JS)

        def shot(label):
            nonlocal shot_n
            if not args.shots:
                return
            shot_n += 1
            page.screenshot(path=os.path.join(args.shots, f"{shot_n:02d}-{label}.png"))

        def wait_focus(pred, timeout=4.0):
            deadline = time.time() + timeout
            last = focus()
            while time.time() < deadline:
                last = focus()
                if pred(last):
                    return last
                page.wait_for_timeout(120)
            return last

        def visible_check(label, f):
            if not f["isBody"] and f["tag"] != "main":
                check(f"focus visible ({label})", f["visible"],
                      f"{f['tag']}.{f['cls']} {f['name']!r}")

        # ── Dashboard, skip link ─────────────────────────────────────
        page.goto(BASE + "/")
        page.wait_for_timeout(2200)
        f = focus()
        check("dashboard search is focused on load (desktop)",
              "Rechercher dans les pads" in f["name"], f)
        first_tabbable = page.evaluate("""() => {
          const els = document.querySelectorAll(
            'a[href], button:not([disabled]), input:not([disabled]),'
            + ' select:not([disabled]), textarea:not([disabled]),'
            + ' [tabindex]:not([tabindex="-1"])');
          const vis = [...els].filter(e => e.offsetParent !== null
            || e.classList.contains('skip-link'));
          return vis[0] ? (vis[0].className + ' ' + vis[0].textContent.trim()) : '';
        }""")
        check("skip link is the first tab stop in DOM order",
              "skip-link" in first_tabbable, first_tabbable)
        shot("dashboard")

        # ── Cmd+K -> document, focus lands in the editor ─────────────
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        f = focus()
        check("Cmd+K opens palette, combobox focused",
              f["role"] == "combobox", f)
        visible_check("palette input", f)
        page.keyboard.type("KB33 Note", delay=30)
        page.wait_for_timeout(900)
        desc = page.evaluate(
            "document.activeElement?.getAttribute('aria-activedescendant')")
        check("palette aria-activedescendant points at the result",
              bool(desc), desc)
        shot("palette-document")
        page.keyboard.press("Enter")
        f = wait_focus(lambda x: x["isEditor"])
        check("opening a document lands focus in the editor", f["isEditor"], f)
        shot("document-opened")

        # ── Edit + autosave ──────────────────────────────────────────
        page.keyboard.press("Control+End")
        page.keyboard.type("\nLigne tapée au clavier KB33.", delay=35)
        deadline = time.time() + 12
        saved = ""
        while time.time() < deadline:
            page.wait_for_timeout(600)
            _, full = api.req("GET", f"/api/pad/{doc_id}")
            saved = full.get("content") or ""
            if "Ligne tapée au clavier KB33." in saved:
                break
        check("typed line is autosaved", "Ligne tapée au clavier KB33." in saved)
        shot("document-edited")

        # ── Cmd+K from inside Monaco, Escape restores ────────────────
        page.keyboard.press("Control+k")
        page.wait_for_timeout(600)
        f = focus()
        check("Cmd+K works from inside the editor", f["role"] == "combobox", f)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        f = focus()
        check("palette Escape returns focus to the editor", f["isEditor"], f)

        # ── Ctrl+M: Tab leaves the editor ────────────────────────────
        page.keyboard.press("Control+m")
        page.wait_for_timeout(400)
        page.keyboard.press("Tab")
        page.wait_for_timeout(400)
        f = focus()
        check("Ctrl+M then Tab leaves the editor", not f["isEditor"], f)
        visible_check("after leaving editor", f)
        page.keyboard.press("Shift+Tab")
        page.wait_for_timeout(400)
        f = focus()
        check("Shift+Tab returns into the editor", f["isEditor"], f)
        page.keyboard.press("Control+m")  # back to indenting Tab
        page.wait_for_timeout(300)

        # ── Cmd+K -> kanban, Tab to card, move it ────────────────────
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        page.keyboard.type("KB33 Kanban", delay=30)
        page.wait_for_timeout(900)
        page.keyboard.press("Enter")
        f = wait_focus(lambda x: x["inMain"] or x["tag"] == "main")
        check("opening a kanban lands focus in the pad", f["inMain"] or f["tag"] == "main", f)
        shot("kanban-opened")
        # Wait for the board data (focus already sits in the pad; a
        # human tabbing during the load would walk past the board).
        page.wait_for_selector('[data-kanban-card-button="card-1"]', timeout=8000)
        tabs = 0
        f = focus()
        while not (f["tag"] == "button" and "Carte clavier un" in f["name"]) and tabs < 25:
            page.keyboard.press("Tab")
            page.wait_for_timeout(90)
            tabs += 1
            f = focus()
            visible_check(f"kanban tab {tabs}", f)
        check("first card reachable by Tab", f["tag"] == "button" and "Carte clavier un" in f["name"],
              f"{tabs} tabs, {f}")
        shot("card-focused")
        page.keyboard.press("Enter")
        page.wait_for_timeout(700)
        f = focus()
        check("card dialog opens with title focused",
              "Titre de la carte" in f["name"], f)
        shot("card-dialog")
        trapped = True
        for _ in range(30):
            page.keyboard.press("Tab")
            page.wait_for_timeout(60)
            if not focus()["inDialog"]:
                trapped = False
                break
        check("card dialog traps Tab", trapped, focus())
        for _ in range(40):
            if page.evaluate("document.activeElement?.id") == "kanban-card-column":
                break
            page.keyboard.press("Tab")
            page.wait_for_timeout(60)
        check("column picker reachable by Tab",
              page.evaluate("document.activeElement?.id") == "kanban-card-column",
              focus())
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(700)
        live = page.evaluate(
            "Array.from(document.querySelectorAll('[aria-live]'))"
            ".map(e => e.innerText).filter(Boolean)")
        check("card move is announced", any("déplacée" in t for t in live), live)
        shot("card-moved-in-dialog")
        page.keyboard.press("Escape")
        page.wait_for_timeout(900)
        f = focus()
        check("Escape closes card dialog, focus back on the card",
              "Carte clavier un" in f["name"], f)
        shot("kanban-after-move")
        _, board = api.req("GET", f"/api/pad/{kb_id}")
        cols = {c["id"]: [card["id"] for card in c["cards"]]
                for c in board.get("columns", [])}
        check("card really moved to En cours (API)",
              "card-1" in cols.get("col-b", []), cols)

        # ── Settings via Cmd+K ───────────────────────────────────────
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        page.keyboard.type("Réglages", delay=30)
        page.wait_for_timeout(900)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1200)
        f = focus()
        check("Settings opens, focus inside the dialog", f["inDialog"], f)
        shot("settings")
        trapped = True
        for _ in range(35):
            page.keyboard.press("Tab")
            page.wait_for_timeout(60)
            if not focus()["inDialog"]:
                trapped = False
                break
        check("Settings traps Tab", trapped, focus())
        page.keyboard.press("Escape")
        page.wait_for_timeout(700)
        f = focus()
        check("Settings Escape restores focus (not body)",
              not f["isBody"] and not f["inDialog"], f)

        # ── Account via Cmd+K ────────────────────────────────────────
        page.keyboard.press("Control+k")
        page.wait_for_timeout(500)
        page.keyboard.type("Compte", delay=30)
        page.wait_for_timeout(900)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1200)
        f = focus()
        check("Account opens, focus inside the dialog", f["inDialog"], f)
        shot("account")
        page.keyboard.press("Escape")
        page.wait_for_timeout(700)
        f = focus()
        check("Account Escape restores focus (not body)",
              not f["isBody"] and not f["inDialog"], f)

        # ── Shortcut help trap ───────────────────────────────────────
        page.keyboard.press("Control+/")
        page.wait_for_timeout(700)
        f = focus()
        check("Cmd+/ opens shortcut help, search focused",
              "raccourci" in f["name"].lower(), f)
        trapped = True
        for _ in range(8):
            page.keyboard.press("Tab")
            page.wait_for_timeout(120)
            if not focus()["inDialog"]:
                trapped = False
                break
        check("shortcut help traps Tab", trapped, focus())
        shot("shortcut-help")
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        check("shortcut help Escape closes it",
              page.evaluate("!document.querySelector('.shortcut__panel')"))
        f = focus()
        check("shortcut help Escape restores focus", not f["isBody"], f)

        # ── Palette over dashboard: Escape closes only the palette ───
        page.keyboard.press("Control+d")
        page.wait_for_timeout(1000)
        check("dashboard opens with Cmd+D",
              page.evaluate("!!document.querySelector('input[placeholder*=\"Rechercher dans les pads\"]')"))
        page.keyboard.press("Control+k")
        page.wait_for_timeout(600)
        page.keyboard.press("Escape")
        page.wait_for_timeout(700)
        still = page.evaluate(
            "!!document.querySelector('input[placeholder*=\"Rechercher dans les pads\"]')")
        check("palette Escape does not close the dashboard behind it", still)
        f = focus()
        check("focus restored after palette over dashboard",
              not f["isBody"], f)
        shot("dashboard-after-palette-escape")

        browser.close()

    failed = [r for r in results if not r["ok"]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    if args.report:
        with open(args.report, "w") as fh:
            json.dump({"base": BASE, "results": results}, fh,
                      ensure_ascii=False, indent=2)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
