"""Noms de fichiers d'export à partir des titres de pads."""
import re


def slugify(title: str) -> str:
    s = title.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "sans-titre"
