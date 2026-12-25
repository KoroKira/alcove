"""Export Markdown d'un pad."""
from app.slugs import slugify


def export_filename(title: str) -> str:
    return slugify(title) + ".md"


def export_markdown(title: str, body: str) -> tuple[str, str]:
    return export_filename(title), f"# {title}\n\n{body}\n"
