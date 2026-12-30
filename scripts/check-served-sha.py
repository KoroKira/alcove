#!/usr/bin/env python3
"""Vérifie le SHA réellement servi après un déploiement (closed-loop QA).

Compare le SHA annoncé par ``GET /api/ops/health`` (champ ``sha``, ou
``version`` pour les anciennes versions qui y mettaient le SHA) au SHA
attendu. Échec bruyant, code de sortie 1, si ça diffère, si le SHA servi
est ``unknown``/``local``, ou si l'endpoint ne répond pas : un
déploiement non confirmé ne doit jamais passer pour réussi.

Usage :
    python3 scripts/check-served-sha.py --expected <sha-déployé> \\
        --url https://<votre-instance>/api/ops/health

``--expected`` accepte un SHA complet ou un préfixe d'au moins 7
caractères. ``--url`` vaut par défaut l'instance locale
``http://127.0.0.1:8000/api/ops/health``.
"""

import argparse
import json
import re
import sys
import urllib.request

HEX_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def served_sha(payload):
    """SHA servi depuis le JSON health, ou None s'il n'est pas prouvable."""
    for field in ("sha", "version"):
        value = str(payload.get(field) or "").strip().lower()
        if HEX_SHA.match(value):
            return value
    return None


def check(payload, expected):
    """Retourne (ok, message) pour un payload health déjà lu."""
    expected = expected.strip().lower()
    if not HEX_SHA.match(expected):
        return False, f"SHA attendu invalide : {expected!r} (7 à 40 hexadécimaux)."
    served = served_sha(payload)
    if served is None:
        return False, (
            "ÉCHEC BRUYANT — SHA servi inconnu : /api/ops/health annonce "
            f"version={payload.get('version')!r} sha={payload.get('sha')!r}. "
            "Déploiement non confirmé, ne pas tester cette version."
        )
    if served.startswith(expected) or expected.startswith(served):
        return True, f"SHA servi confirmé : {served} (attendu {expected})."
    return False, (
        f"ÉCHEC BRUYANT — SHA servi {served} != SHA déployé attendu "
        f"{expected}. La prod ne sert pas le commit déployé : "
        "déploiement non confirmé, alerter l'orchestrateur."
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected", required=True, help="SHA déployé attendu")
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8000/api/ops/health",
        help="URL de GET /api/ops/health de l'instance",
    )
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args(argv)
    try:
        with urllib.request.urlopen(args.url, timeout=args.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # réseau, HTTP, JSON : tout échoue bruyamment
        print(
            f"ÉCHEC BRUYANT — {args.url} illisible ({exc.__class__.__name__}: {exc}). "
            "Déploiement non confirmé.",
            file=sys.stderr,
        )
        return 1
    ok, message = check(payload, args.expected)
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
