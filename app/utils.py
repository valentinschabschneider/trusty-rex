import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

from deepdiff import DeepDiff, DeepHash
from fastapi import HTTPException, Query, status

from app.api.routes.schemas import RecordStateDiff, ValueChange
from app.matching import deep_diff_differences, find_differences
from app.models import RecordStateBase


class DiffNotation(str, Enum):
    python = "python"
    dot = "dot"


CHANGE_TYPES = [
    "values_changed",
    "type_changes",
    "reordered",
    "dictionary_item_added",
    "iterable_item_added",
    "dictionary_item_removed",
    "iterable_item_removed",
]
SHORT_CHANGE_TYPES = {
    "values_changed": "changed",
    "type_changes": "changed",
    "dictionary_item_added": "added",
    "iterable_item_added": "added",
    "dictionary_item_removed": "removed",
    "iterable_item_removed": "removed",
}


@dataclass
class DiffOptions:
    """Query parameters of everything that returns a diff."""

    notation: DiffNotation = DiffNotation.python
    include_values: Annotated[
        bool, Query(description="Add a list of changes with the old and new values")
    ] = False
    match_by: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=255,
            description="Compare list items that have the same value in this field, "
            "for example id. Lists are compared by position if an item lacks the "
            "field or two items have the same value.",
        ),
    ] = None


def check_json(*values: Any):
    """
    Python also reads and writes values that are not valid JSON. Postgres refuses
    some of them, and others can be saved but never returned.
    """
    try:
        json.dumps(values, allow_nan=False, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        detail = "Text contains invalid Unicode characters"
    except ValueError:
        detail = "Numbers must be finite, NaN and Infinity are not valid JSON"
    else:
        return

    # Not a validation error, those contain the input and could not be returned
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def generate_diff_any(base: Any, other: Any):
    return DeepDiff(
        base,
        other,
        threshold_to_diff_deeper=0,
    )


def has_changes(diff: dict) -> bool:
    return any(diff.values())


def generate_diff(base: Any, other: Any, options: DiffOptions) -> dict:
    if options.match_by is None:
        differences = list(deep_diff_differences(generate_diff_any(base, other)))
    else:
        differences = list(find_differences(base, other, options.match_by))

    # In the order of the API, whatever the order of finding them was
    differences.sort(key=lambda difference: CHANGE_TYPES.index(difference.kind))

    convert = (
        convert_diff_path_to_dot_notation
        if options.notation == DiffNotation.dot
        else lambda path: path
    )
    diff = {}

    for difference in differences:
        # The list as a whole is a value that changed
        kind = "values_changed" if difference.kind == "reordered" else difference.kind
        diff.setdefault(kind, []).append(convert(difference.path))

    if options.include_values:
        diff["changes"] = [
            ValueChange(
                path=convert(difference.path),
                type=SHORT_CHANGE_TYPES.get(difference.kind, difference.kind),
                old=difference.old,
                new=difference.new,
            )
            for difference in differences
        ]

    return diff


def generate_diffs(
    record_states: list[RecordStateBase], options: DiffOptions
) -> list[RecordStateDiff]:
    diff_pairs = [
        (
            record_states[i],
            (
                {}
                if i == 0
                else generate_diff(
                    record_states[i - 1].data, record_states[i].data, options
                )
            ),
        )
        for i in range(0, len(record_states))
    ]

    return [
        RecordStateDiff(
            id=pair[0].id,
            key=pair[0].key,
            data=pair[0].data,
            meta=pair[0].meta,
            schema_version=pair[0].schema_version,
            created_at=pair[0].created_at,
            diff_to_previous=pair[1] if has_changes(pair[1]) else None,
            hash=DeepHash(pair[0].data)[pair[0].data],
        )
        for pair in diff_pairs
    ]


def convert_diff_path_to_dot_notation(path):
    # Replace ['key'] with .key
    path = re.sub(r"\['([^']+)'\]", r".\1", path)
    # Ensure the path does not start with a dot
    if path.startswith("."):
        path = path[1:]
    # Remove 'root.' if it's at the start
    if path.startswith("root."):
        path = path[5:]
    return path
