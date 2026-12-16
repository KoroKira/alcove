"""Pure element reconciliation for canvas pads (issue #55).

Extracted from ``workers/canvas_worker.py`` so the merge rule can be unit
tested and benchmarked without Redis/Postgres/FastAPI imports
(``scripts/loadtest/bench_canvas_worker.py``). The worker keeps ownership of
transport and persistence; this module only decides, for a batch of client
elements, which copy of each element wins.

Elements are Excalidraw objects owned by the frontend; only
``id``/``version``/``versionNonce``/``index`` are read here, so they stay
plain dicts rather than a fake exhaustive TypedDict.

Merge rule (same as the frontend ``reconcileElements``): higher ``version``
wins; on a tie the lower ``versionNonce`` wins. That makes simultaneous
same-version edits converge deterministically on every peer.

Performance (issue #55, docs/CANVAS_PERFORMANCE.md): the common realtime
case is a 1-element diff against a multi-thousand-element pad, paid on
every drag frame. ``reconcile_elements`` therefore merges in place by id
position and only pays the full fractional-index sort when an accepted
element is new, changed its ``index``, or the stored list was not already
in index order. Change detection avoids deep dict comparison except for
the equal-version/equal-nonce case, where content is the only signal.
"""

from typing import Dict, List, Optional, Tuple

# A JSON object as decoded from the wire / Redis / DB.
JsonObject = Dict[str, object]


def should_discard_client_element(
    server_element: Optional[JsonObject],
    client_element: JsonObject,
) -> bool:
    """True when the server copy wins over the incoming client copy."""
    if not server_element:
        # No server version, accept client version
        return False

    # Get versions for comparison
    server_version = server_element.get("version", 0)
    client_version = client_element.get("version", 0)

    # Compare versions - higher version wins
    if client_version < server_version:
        return True

    if client_version > server_version:
        return False

    # If versions are equal, use versionNonce as tie-breaker
    server_nonce = server_element.get("versionNonce", 0)
    client_nonce = client_element.get("versionNonce", 0)

    # Lower nonce wins (same behavior as Excalidraw frontend)
    return client_nonce > server_nonce


def _sort_key(elem: JsonObject):
    index = elem.get("index")
    if not index:
        return ("", elem.get("id", ""))
    return (index, elem.get("id", ""))


def order_by_fractional_index(elements: List[JsonObject]) -> List[JsonObject]:
    """Sort elements by their fractional index."""
    return sorted(elements, key=_sort_key)


def _is_in_index_order(elements: List[JsonObject]) -> bool:
    previous = None
    for elem in elements:
        key = _sort_key(elem)
        if previous is not None and key < previous:
            return False
        previous = key
    return True


def reconcile_elements(
    server_elements: List[JsonObject],
    client_elements: List[JsonObject],
) -> Tuple[List[JsonObject], bool]:
    """Reconcile incoming elements with current server state.

    Returns:
        Tuple of (reconciled_elements, has_changes). ``has_changes`` is
        False when every accepted client element was already the stored
        copy, so callers can skip rewriting the pad cache.
    """
    # Position of each stored element, so accepted updates replace in
    # place instead of rebuilding (and re-sorting) the whole list.
    positions: Dict[object, int] = {}
    for position, elem in enumerate(server_elements):
        elem_id = elem.get("id")
        if elem_id in positions:
            # Duplicate stored ids (corrupt/legacy data): fall back to the
            # rebuild path below, which deduplicates last-wins.
            return _reconcile_rebuild(server_elements, client_elements)
        positions[elem_id] = position

    reconciled = list(server_elements)
    processed_ids = set()
    has_changes = False
    order_dirty = not _is_in_index_order(server_elements)

    for client_elem in client_elements:
        elem_id = client_elem.get("id")
        if not elem_id or elem_id in processed_ids:
            continue
        processed_ids.add(elem_id)

        position = positions.get(elem_id)
        server_elem = reconciled[position] if position is not None else None

        if should_discard_client_element(server_elem, client_elem):
            continue

        if server_elem is None:
            positions[elem_id] = len(reconciled)
            reconciled.append(client_elem)
            has_changes = True
            order_dirty = True
            continue

        # Accepted over an existing copy. A version/nonce difference is
        # itself a change (the stored dict would differ); only the
        # equal-version/equal-nonce case needs a deep comparison.
        if (
            client_elem.get("version", 0) != server_elem.get("version", 0)
            or client_elem.get("versionNonce", 0) != server_elem.get("versionNonce", 0)
            or client_elem != server_elem
        ):
            has_changes = True
        if client_elem.get("index") != server_elem.get("index"):
            order_dirty = True
        reconciled[position] = client_elem

    if order_dirty:
        reconciled = order_by_fractional_index(reconciled)
    return reconciled, has_changes


def _reconcile_rebuild(
    server_elements: List[JsonObject],
    client_elements: List[JsonObject],
) -> Tuple[List[JsonObject], bool]:
    """Original rebuild-and-sort merge; deduplicates stored ids last-wins."""
    server_elements_map = {elem["id"]: elem for elem in server_elements}
    reconciled_elements = []
    processed_ids = set()
    has_changes = False

    for client_elem in client_elements:
        elem_id = client_elem.get("id")
        if not elem_id or elem_id in processed_ids:
            continue

        server_elem = server_elements_map.get(elem_id)

        if should_discard_client_element(server_elem, client_elem):
            reconciled_elements.append(server_elem)
        else:
            reconciled_elements.append(client_elem)
            if not server_elem or client_elem != server_elem:
                has_changes = True

        processed_ids.add(elem_id)

    for elem_id, server_elem in server_elements_map.items():
        if elem_id not in processed_ids:
            reconciled_elements.append(server_elem)

    return order_by_fractional_index(reconciled_elements), has_changes


class ElementIndex:
    """Position index over a stored element list for O(diff) merges.

    ``reconcile_elements`` rebuilds the id->position map and re-checks
    fractional-index order on every call: O(pad) per realtime message
    even for a 1-element drag diff (issue #55). A worker that holds the
    pad in memory can build this index once and apply the common case
    (existing elements, unchanged ``index``) in place in O(diff).

    ``apply`` returns ``None`` without mutating anything when the diff
    needs the full merge (new element, ``index`` change); the caller
    then falls back to ``reconcile_elements`` and rebuilds the index.
    Construction returns ``None`` (via ``build``) for stored lists the
    fast path cannot represent: non-dict entries, missing/duplicate
    ids, or a list not already in fractional-index order. Those pads
    keep the exact legacy behaviour, including its handling of legacy
    schema deviations.
    """

    __slots__ = ("elements", "positions")

    def __init__(self, elements: List[JsonObject], positions: Dict[object, int]):
        self.elements = elements
        self.positions = positions

    @classmethod
    def build(cls, elements: object) -> Optional["ElementIndex"]:
        if not isinstance(elements, list):
            return None
        positions: Dict[object, int] = {}
        for position, elem in enumerate(elements):
            if not isinstance(elem, dict):
                return None
            elem_id = elem.get("id")
            if not elem_id or elem_id in positions:
                return None
            positions[elem_id] = position
        if not _is_in_index_order(elements):
            return None
        return cls(elements, positions)

    def apply(self, client_elements: List[JsonObject]) -> Optional[bool]:
        """Merge a diff in place; True/False = changed, None = fallback."""
        # Pre-scan (no mutation): anything the in-place merge cannot
        # represent defers to reconcile_elements on the untouched list.
        processed_ids = set()
        accepted = []
        for client_elem in client_elements:
            elem_id = client_elem.get("id")
            if not elem_id or elem_id in processed_ids:
                continue
            processed_ids.add(elem_id)
            position = self.positions.get(elem_id)
            if position is None:
                return None  # new element: insertion + sort
            server_elem = self.elements[position]
            if should_discard_client_element(server_elem, client_elem):
                continue
            if client_elem.get("index") != server_elem.get("index"):
                return None  # reorder: full merge sorts
            accepted.append((position, server_elem, client_elem))

        has_changes = False
        for position, server_elem, client_elem in accepted:
            if (
                client_elem.get("version", 0) != server_elem.get("version", 0)
                or client_elem.get("versionNonce", 0) != server_elem.get("versionNonce", 0)
                or client_elem != server_elem
            ):
                has_changes = True
            self.elements[position] = client_elem
        return has_changes
