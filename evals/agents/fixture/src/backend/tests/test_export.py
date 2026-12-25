from app.export import export_filename, export_markdown


def test_export_filename_ascii():
    assert export_filename("Plan de cours 2") == "plan-de-cours-2.md"


def test_export_filename_empty():
    assert export_filename("!!!") == "sans-titre.md"


def test_export_markdown_heading():
    name, text = export_markdown("Notes", "corps")
    assert name == "notes.md" and text.startswith("# Notes")
