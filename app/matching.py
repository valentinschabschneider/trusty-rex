"""
Compares lists by a field of their items, such as an id, instead of by position.

DeepDiff can do that too (iterable_compare_func), but its paths then mix old and
new positions. Everything that is not matched is reported like DeepDiff does.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from deepdiff import DeepDiff


@dataclass(frozen=True)
class Difference:
    # Named like in DeepDiff, or "reordered"
    kind: str
    path: str
    old: Any = None
    new: Any = None


def key_path(path: str, key: str) -> str:
    quote = '"' if "'" in key else "'"
    return f"{path}[{quote}{key}{quote}]"


def index_items(items: list, field: str) -> dict[str, Any] | None:
    """The items by their field as JSON, or None if they can't be told apart."""
    indexed = {}

    for item in items:
        value = item.get(field) if isinstance(item, dict) else None

        if isinstance(value, bool) or not isinstance(value, str | int | float):
            return None

        # As JSON, because 1 and "1" are different, but 1 and 1.0 are equal keys
        key = json.dumps(value, ensure_ascii=False)

        if key in indexed:
            return None

        indexed[key] = item

    return indexed


def find_differences(old: Any, new: Any, field: str, path: str = "root") -> Iterator[Difference]:
    if type(old) is not type(new):
        yield Difference("type_changes", path, old, new)
    elif isinstance(old, dict):
        for key in old:
            if key in new:
                yield from find_differences(old[key], new[key], field, key_path(path, key))
            else:
                yield Difference("dictionary_item_removed", key_path(path, key), old=old[key])
        for key in new:
            if key not in old:
                yield Difference("dictionary_item_added", key_path(path, key), new=new[key])
    elif isinstance(old, list):
        yield from find_list_differences(old, new, field, path)
    elif old != new:
        yield Difference("values_changed", path, old, new)


def find_list_differences(old: list, new: list, field: str, path: str) -> Iterator[Difference]:
    old_items, new_items = index_items(old, field), index_items(new, field)

    if old_items is not None and new_items is not None:
        for key, item in old_items.items():
            item_path = f"{path}[{field}={key}]"
            if key in new_items:
                yield from find_differences(item, new_items[key], field, item_path)
            else:
                yield Difference("iterable_item_removed", item_path, old=item)
        for key, item in new_items.items():
            if key not in old_items:
                yield Difference("iterable_item_added", f"{path}[{field}={key}]", new=item)

        old_order = [key for key in old_items if key in new_items]
        new_order = [key for key in new_items if key in old_items]

        if old_order != new_order:
            yield Difference(
                "reordered",
                path,
                [old_items[key][field] for key in old_order],
                [new_items[key][field] for key in new_order],
            )
    elif not any(isinstance(item, dict | list) for item in old + new):
        # DeepDiff finds out which of the simple values were added or removed
        for difference in deep_diff_differences(DeepDiff(old, new, threshold_to_diff_deeper=0)):
            yield Difference(
                difference.kind,
                path + difference.path.removeprefix("root"),
                difference.old,
                difference.new,
            )
    else:
        for i, (old_item, new_item) in enumerate(zip(old, new)):
            yield from find_differences(old_item, new_item, field, f"{path}[{i}]")
        for i in range(len(new), len(old)):
            yield Difference("iterable_item_removed", f"{path}[{i}]", old=old[i])
        for i in range(len(old), len(new)):
            yield Difference("iterable_item_added", f"{path}[{i}]", new=new[i])


def deep_diff_differences(diff: DeepDiff) -> Iterator[Difference]:
    for kind, levels in diff.tree.items():
        for level in levels:
            yield Difference(
                kind,
                level.path(),
                None if kind.endswith("_added") else level.t1,
                None if kind.endswith("_removed") else level.t2,
            )
