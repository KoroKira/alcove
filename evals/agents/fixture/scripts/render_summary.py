#!/usr/bin/env python3
"""Résumé texte d'un export de pads (JSON) : une ligne par pad."""
import json
import sys


def main(path: str) -> int:
    pads = json.load(open(path))
    for p in sorted(pads, key=lambda p: p["id"]):
        print(f"{p['id']:>3}  {p['title']}  ({len(p['body'].split())} mots)")
    print(f"total : {len(pads)} pads")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
