import pytest

NO_CHANGES = {
    "values_changed": [],
    "iterable_item_added": [],
    "iterable_item_removed": [],
    "dictionary_item_added": [],
    "dictionary_item_removed": [],
    "type_changes": [],
    "changes": None,
}

# old data, new data, changes in python notation, changes in dot notation
CASES = {
    "value changed": (
        {"a": {"b": 1}},
        {"a": {"b": 2}},
        {"values_changed": ["root['a']['b']"]},
        {"values_changed": ["a.b"]},
    ),
    "key added": (
        {"a": 1},
        {"a": 1, "b": {"c": 2}},
        {"dictionary_item_added": ["root['b']"]},
        {"dictionary_item_added": ["b"]},
    ),
    "key removed": (
        {"a": 1, "b": 2},
        {"a": 1},
        {"dictionary_item_removed": ["root['b']"]},
        {"dictionary_item_removed": ["b"]},
    ),
    "type changed": (
        {"a": 1},
        {"a": "1"},
        {"type_changes": ["root['a']"]},
        {"type_changes": ["a"]},
    ),
    "true and 1 are different": (
        {"a": [True]},
        {"a": [1]},
        {"type_changes": ["root['a'][0]"]},
        {"type_changes": ["a[0]"]},
    ),
    "list item added": (
        {"a": [1]},
        {"a": [1, 2, 3]},
        {"iterable_item_added": ["root['a'][1]", "root['a'][2]"]},
        {"iterable_item_added": ["a[1]", "a[2]"]},
    ),
    "list item removed": (
        {"a": [{"b": 1}, {"b": 2}]},
        {"a": [{"b": 1}]},
        {"iterable_item_removed": ["root['a'][1]"]},
        {"iterable_item_removed": ["a[1]"]},
    ),
    "value in list item changed": (
        {"a": [{"b": 1}]},
        {"a": [{"b": 2}]},
        {"values_changed": ["root['a'][0]['b']"]},
        {"values_changed": ["a[0].b"]},
    ),
    "list as data": (
        [1, 2],
        [1, 3],
        {"values_changed": ["root[1]"]},
        {"values_changed": ["root[1]"]},
    ),
    "several changes": (
        {"a": 1, "b": 1, "c": [1]},
        {"a": 2, "c": [1, 2], "d": 1},
        {
            "values_changed": ["root['a']"],
            "dictionary_item_removed": ["root['b']"],
            "dictionary_item_added": ["root['d']"],
            "iterable_item_added": ["root['c'][1]"],
        },
        {
            "values_changed": ["a"],
            "dictionary_item_removed": ["b"],
            "dictionary_item_added": ["d"],
            "iterable_item_added": ["c[1]"],
        },
    ),
    "no changes": ({"a": [1, 2]}, {"a": [1, 2]}, {}, {}),
}


@pytest.mark.parametrize("notation", [None, "python", "dot"])
@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_all_endpoints_report_the_same_changes(client, logbook, case, notation):
    old, new, python_changes, dot_changes = case
    changes = dot_changes if notation == "dot" else python_changes
    expected = NO_CHANGES | changes
    params = {"notation": notation} if notation else {}
    url = logbook.record_url()

    first = logbook.save(old)
    preview = client.post(f"{url}/preview-diff", params=params, json={"data": new})
    second = logbook.save(new)
    compare = client.get(
        f"{url}/{first['id']}/compare",
        params={"other_record_state_id": second["id"], **params},
    )
    history = logbook.history(**params)

    assert preview.status_code == 200, preview.text
    assert preview.json() == expected
    assert compare.status_code == 200, compare.text
    assert compare.json() == expected
    assert history[0]["diff_to_previous"] is None
    assert history[1]["diff_to_previous"] == (expected if changes else None)


@pytest.mark.parametrize("notation", [None, "python", "dot"])
@pytest.mark.parametrize("prevent_no_changes", [True, False])
def test_saving_returns_the_diff_of_the_history(logbook, notation, prevent_no_changes):
    params = {"notation": notation} if notation else {}
    save_params = params | {
        "include_diff": True,
        "prevent_no_changes": prevent_no_changes,
    }

    logbook.save({"a": {"b": 1}}, record="other")
    first = logbook.save({"a": {"b": 1}}, params=save_params)
    second = logbook.save({"a": {"b": 2}, "c": 1}, params=save_params)

    history = logbook.history(**params)
    assert first["diff_to_previous"] is None
    assert second["diff_to_previous"] == history[1]["diff_to_previous"]
    assert second["diff_to_previous"]["values_changed"]


def test_saving_the_same_data_has_no_diff(logbook):
    logbook.save({"a": 1})

    assert logbook.save({"a": 1}, params={"include_diff": True})["diff_to_previous"] is None


def test_saving_returns_no_diff_by_default(logbook):
    logbook.save({"a": 1})

    assert "diff_to_previous" not in logbook.save({"a": 2})


def test_preview_saves_nothing(client, logbook):
    logbook.save({"a": 1})

    client.post(f"{logbook.record_url()}/preview-diff", json={"data": {"a": 2}})

    assert [state["data"] for state in logbook.history()] == [{"a": 1}]


def test_compare_with_latest(client, logbook):
    first = logbook.save({"a": 1})
    logbook.save({"a": 2})
    logbook.save({"a": 1, "b": 1})

    response = client.get(
        f"{logbook.record_url()}/{first['id']}/compare",
        params={"other_record_state_id": "latest"},
    )

    assert response.json() == NO_CHANGES | {"dictionary_item_added": ["root['b']"]}


def test_missing_states(client, logbook):
    url = logbook.record_url()
    params = {"other_record_state_id": "latest"}

    assert client.get(f"{url}/latest/compare", params=params).status_code == 404
    assert client.post(f"{url}/preview-diff", json={"data": {}}).status_code == 404


def test_hash_depends_only_on_the_data(logbook):
    logbook.save({"a": 1, "b": [1, 2]}, meta={"user": "bob"})
    logbook.save({"b": [1, 2], "a": 1}, meta={"user": "eve"})
    logbook.save({"a": 1, "b": [1, 3]})

    first, second, third = [state["hash"] for state in logbook.history()]

    assert first == second
    assert first != third
