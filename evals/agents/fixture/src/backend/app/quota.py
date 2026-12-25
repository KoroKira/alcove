"""Quota de stockage d'un espace de travail."""


def percent_used(used_mb: int, total_mb: int) -> float:
    """Pourcentage utilisé, arrondi à une décimale (0 si quota nul)."""
    if total_mb <= 0:
        return 0.0
    return float(used_mb * 100 // total_mb)


def is_over(used_mb: int, total_mb: int) -> bool:
    return total_mb > 0 and used_mb > total_mb
