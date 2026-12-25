"""Index inversé minimal des pads (mot -> ids de pads, triés)."""


def tokenize(text: str) -> list[str]:
    return [w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split() if len(w) > 2]


def build_index(pads: list[tuple[int, str]]) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for pad_id, text in pads:
        for word in tokenize(text):
            ids = index.setdefault(word, [])
            if pad_id not in ids:
                ids.append(pad_id)
                ids.sort()
    return index
