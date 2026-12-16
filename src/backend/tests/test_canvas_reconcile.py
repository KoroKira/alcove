"""Unit tests for the pure canvas reconcile rule (issue #55).

The merge rule must stay identical to the frontend reconcileElements:
higher version wins, lower versionNonce wins ties. These tests pin the
semantics the fast path in workers/canvas_reconcile.py has to preserve,
including the has_changes flag that lets the worker skip rewriting the
full pad cache when a resync changes nothing.
"""

from workers.canvas_reconcile import reconcile_elements, should_discard_client_element


def el(id_, version=1, nonce=100, index=None, x=0.0):
    return {
        "id": id_,
        "type": "rectangle",
        "x": x,
        "version": version,
        "versionNonce": nonce,
        "index": index if index is not None else f"a{id_}",
        "isDeleted": False,
    }


def test_higher_version_wins():
    server = [el("a", version=2, nonce=50, x=1.0)]
    client = [el("a", version=3, nonce=999, x=2.0)]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is True
    assert reconciled[0]["x"] == 2.0


def test_lower_version_is_discarded():
    server = [el("a", version=5, x=1.0)]
    client = [el("a", version=4, x=2.0)]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is False
    assert reconciled[0]["x"] == 1.0


def test_tie_lower_nonce_wins_both_ways():
    server = [el("a", version=2, nonce=200, x=1.0)]
    winner = [el("a", version=2, nonce=100, x=2.0)]
    reconciled, changed = reconcile_elements(server, winner)
    assert changed is True
    assert reconciled[0]["x"] == 2.0

    loser = [el("a", version=2, nonce=300, x=3.0)]
    reconciled, changed = reconcile_elements(server, loser)
    assert changed is False
    assert reconciled[0]["x"] == 1.0


def test_identical_full_resync_reports_no_change():
    server = [el(f"{i:03d}", version=3, nonce=i) for i in range(100)]
    client = [dict(e) for e in server]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is False
    assert [e["id"] for e in reconciled] == [e["id"] for e in server]


def test_equal_version_and_nonce_with_different_content_is_a_change():
    server = [el("a", version=2, nonce=100, x=1.0)]
    client = [el("a", version=2, nonce=100, x=9.0)]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is True
    assert reconciled[0]["x"] == 9.0


def test_new_element_is_inserted_in_index_order():
    server = [el("a", index="a0"), el("c", index="a2")]
    client = [el("b", index="a1")]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is True
    assert [e["id"] for e in reconciled] == ["a", "b", "c"]


def test_index_change_reorders():
    server = [el("a", index="a0"), el("b", index="a1")]
    client = [el("a", version=2, index="a9")]
    reconciled, changed = reconcile_elements(server, client)
    assert changed is True
    assert [e["id"] for e in reconciled] == ["b", "a"]


def test_unsorted_stored_list_is_sorted_on_output():
    server = [el("b", index="a1"), el("a", index="a0")]
    reconciled, changed = reconcile_elements(server, [el("b", version=2, index="a1")])
    assert [e["id"] for e in reconciled] == ["a", "b"]


def test_duplicate_client_ids_first_wins():
    server = [el("a", version=1, x=0.0)]
    client = [el("a", version=2, x=1.0), el("a", version=3, x=2.0)]
    reconciled, _ = reconcile_elements(server, client)
    assert reconciled[0]["x"] == 1.0


def test_elements_without_id_are_ignored():
    server = [el("a")]
    reconciled, changed = reconcile_elements(server, [{"version": 9}, {"id": None}])
    assert changed is False
    assert [e["id"] for e in reconciled] == ["a"]


def test_duplicate_stored_ids_deduplicate_last_wins():
    server = [el("a", version=1, x=1.0), el("a", version=1, x=2.0), el("b")]
    reconciled, _ = reconcile_elements(server, [])
    assert [e["id"] for e in reconciled] == ["a", "b"]
    assert reconciled[0]["x"] == 2.0


def test_input_list_is_not_mutated():
    server = [el("a", version=1), el("b", version=1)]
    snapshot = [dict(e) for e in server]
    reconcile_elements(server, [el("a", version=2, x=5.0), el("c")])
    assert server == snapshot


def test_should_discard_without_server_copy():
    assert should_discard_client_element(None, el("a")) is False
    assert should_discard_client_element({}, el("a")) is False


# ── ElementIndex fast path (issue #55 structural lot) ────────────────
# The index must be a pure optimisation: for every diff it accepts, the
# result equals reconcile_elements; for every diff it refuses (None),
# the stored list is untouched so the caller can run the full merge.

from workers.canvas_reconcile import ElementIndex


def _scene(n=50):
    return [el(f"{i:03d}", version=3, nonce=100 + i, index=f"a{i:04d}", x=float(i))
            for i in range(n)]


def test_index_apply_matches_reconcile_for_existing_element():
    server = _scene()
    diff = [el("025", version=4, nonce=7, index="a0025", x=99.0)]
    expected, expected_changed = reconcile_elements([dict(e) for e in server], diff)
    index = ElementIndex.build(server)
    assert index is not None
    assert index.apply(diff) is expected_changed is True
    assert server == expected


def test_index_apply_discarded_and_identical_report_no_change():
    server = _scene()
    index = ElementIndex.build(server)
    assert index.apply([el("010", version=2, nonce=1, index="a0010", x=5.0)]) is False
    assert index.apply([dict(server[10])]) is False
    assert server == _scene()


def test_index_apply_equal_version_nonce_content_change():
    server = _scene()
    index = ElementIndex.build(server)
    changed = dict(server[3], x=123.0)
    assert index.apply([changed]) is True
    assert server[3]["x"] == 123.0


def test_index_apply_new_element_falls_back_without_mutating():
    server = _scene()
    snapshot = [dict(e) for e in server]
    index = ElementIndex.build(server)
    assert index.apply([
        el("001", version=9, index="a0001", x=1.0),
        el("new", version=1, index="a9999"),
    ]) is None
    assert server == snapshot


def test_index_apply_index_change_falls_back_without_mutating():
    server = _scene()
    snapshot = [dict(e) for e in server]
    index = ElementIndex.build(server)
    assert index.apply([el("001", version=9, index="a9999")]) is None
    assert server == snapshot


def test_index_apply_duplicate_client_ids_first_wins():
    server = _scene()
    index = ElementIndex.build(server)
    assert index.apply([
        el("002", version=4, index="a0002", x=1.0),
        el("002", version=5, index="a0002", x=2.0),
    ]) is True
    assert server[2]["x"] == 1.0


def test_index_build_rejects_unindexable_lists():
    assert ElementIndex.build("nope") is None
    assert ElementIndex.build([{"version": 1}]) is None  # missing id
    assert ElementIndex.build([el("a"), el("a")]) is None  # duplicate id
    assert ElementIndex.build([el("b", index="a2"), el("a", index="a1")]) is None
    assert ElementIndex.build([el("a"), "junk"]) is None
    assert ElementIndex.build([]) is not None
