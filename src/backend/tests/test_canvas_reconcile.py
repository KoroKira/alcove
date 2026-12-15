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
