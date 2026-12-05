"""Parse the box-drawing tables used in Korean 별표 text.

The legacy corpus stores annex tables as plain text with box-drawing
characters (┏ ┃ ┠ ┼ ┨ ┗). This parser reconstructs the common rectangular
form and, when the border information is sufficient, merged cells:

* a missing vertical separator inside a row is a ``colspan``;
* a missing horizontal separator between two rows is a ``rowspan``.

If the geometry cannot be recovered, the parser falls back to the old
rectangular cell split so that the annex is still emitted as a table.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_TABLE_CHARS = set(
    "┏┓┗┛┠┨┯┷┬┼┴├┤┥┪┣┫╋┃│─━"
    "┌┐└┘"
    "╔╗╚╝╠╣╦╩╬║═"
)
_HORIZONTAL_CHARS = set("─━═")
_VERTICAL_CHARS = set("│┃║")
_BOUNDARY_CHARS = set(
    "┏┓┗┛┠┨┯┷┬┼┴├┤┥┪┣┫╋"
    "┌┐└┘"
    "╔╗╚╝╠╣╦╩╬"
)
_VERTICAL_RE = re.compile(r"[│┃║]")
_CELL_TRIM = "".join(sorted(_TABLE_CHARS)) + "\x00"


def is_table_line(line: str) -> bool:
    return any(char in _TABLE_CHARS for char in line)


def _expand_line(line: str) -> str:
    """Pad full-width characters to two display positions.

    Box-drawing borders are drawn in display columns, while Korean text uses
    two-column glyphs. Codepoint positions therefore drift; expanding wide
    characters with a ``\\x00`` sentinel lets the geometry use display width.
    ``_clean_cell`` removes the sentinel when extracting text.
    """
    return "".join(
        char + "\x00"
        if unicodedata.east_asian_width(char) in ("W", "F", "A")
        else char
        for char in line
    )


def _clean_cell(value: str) -> str:
    value = value.replace("\x00", "")
    value = value.strip(_CELL_TRIM)
    value = "".join(" " if char in _TABLE_CHARS else char for char in value)
    return re.sub(r"\s+", " ", value).strip()


def _is_separator(line: str) -> bool:
    stripped = line.strip()
    if not stripped or not any(char in _HORIZONTAL_CHARS for char in stripped):
        return False
    return all(
        char in _TABLE_CHARS or char.isspace() or char == "\x00"
        for char in stripped
    )


def _is_content_line(line: str) -> bool:
    if not any(char in _VERTICAL_CHARS for char in line):
        return False
    return not _is_separator(line)


def _column_ranges(lines: list[str]) -> list[tuple[int, int]] | None:
    candidates: list[tuple[int, int, int, list[int]]] = []
    for index, line in enumerate(lines):
        if not _is_separator(line):
            continue
        positions = [
            position
            for position, char in enumerate(line)
            if char in _BOUNDARY_CHARS or char in _VERTICAL_CHARS
        ]
        if len(positions) >= 2:
            # Prefer the top border over an internal separator.
            priority = 2 if any(char in line for char in "┏┳┯┌┬╔╦") else 1
            candidates.append((priority, len(positions), -index, sorted(set(positions))))
    if not candidates:
        # No border line: derive boundaries from the content lines.
        for line in lines:
            if not _is_content_line(line):
                continue
            positions = [
                position
                for position, char in enumerate(line)
                if char in _VERTICAL_CHARS
            ]
            if len(positions) >= 2:
                candidates.append((0, len(positions), 0, sorted(set(positions))))
    if not candidates:
        return None
    positions = max(candidates, key=lambda item: (item[0], item[1], item[2]))[3]
    if len(positions) < 2:
        return None
    ranges: list[tuple[int, int]] = []
    for start, end in zip(positions, positions[1:]):
        if end - start < 2:
            return None
        ranges.append((start + 1, end - 1))
    return ranges


def _raw_cells(line: str, ranges: list[tuple[int, int]]) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    for column, (start, end) in enumerate(ranges):
        text = _clean_cell(line[start:end + 1])
        left_boundary = start - 1
        merged = (
            column > 0
            and 0 <= left_boundary < len(line)
            and line[left_boundary] not in _VERTICAL_CHARS
        )
        if merged and cells:
            cells[-1]["colspan"] += 1
            cells[-1]["end_col"] = column
            if text:
                cells[-1]["text"] = f"{cells[-1]['text']} {text}".strip()
        else:
            cells.append({
                "text": text,
                "colspan": 1,
                "rowspan": 1,
                "start_col": column,
                "end_col": column,
            })
    return cells


def _split_cells(line: str) -> list[str]:
    parts = _VERTICAL_RE.split(line)
    if parts and not parts[0].strip(_CELL_TRIM):
        parts = parts[1:]
    if parts and not parts[-1].strip(_CELL_TRIM):
        parts = parts[:-1]
    return [_clean_cell(part) for part in parts]


def _aligned(line: str, ranges: list[tuple[int, int]]) -> bool:
    """True when a content line's vertical bars line up with the border grid.

    Legacy eflaw annex text mixes one-codepoint and two-column East Asian
    glyphs, so some rows are visually aligned but not codepoint aligned. Those
    rows are split by their own vertical bars instead of the border geometry.
    """
    expected = [start - 1 for start, _end in ranges[1:]]
    expected.append(ranges[-1][1] + 1)
    actual = [
        position for position, char in enumerate(line) if char in _VERTICAL_CHARS
    ]
    for position in expected:
        if not any(abs(candidate - position) <= 1 for candidate in actual):
            return False
    return True


def _row_cells(line: str, ranges: list[tuple[int, int]]) -> list[dict[str, Any]]:
    if _aligned(line, ranges):
        return _raw_cells(line, ranges)
    parts = _split_cells(line)
    if len(parts) == len(ranges):
        return [
            {
                "text": text,
                "colspan": 1,
                "rowspan": 1,
                "start_col": column,
                "end_col": column,
            }
            for column, text in enumerate(parts)
        ]
    return _raw_cells(line, ranges)


def _has_horizontal(line: str | None, start: int, end: int) -> bool:
    if line is None:
        return True
    return any(char in _HORIZONTAL_CHARS for char in line[start:end + 1])


def _separator_before(lines: list[str], index: int) -> str | None:
    for position in range(index - 1, -1, -1):
        line = lines[position]
        if _is_separator(line):
            return line
        if line.strip():
            return None
    return None


def _contiguous(values: list[int]) -> list[list[int]]:
    groups: list[list[int]] = []
    for value in values:
        if not groups or value != groups[-1][-1] + 1:
            groups.append([value])
        else:
            groups[-1].append(value)
    return groups


def _is_continuation(
    previous_cells: list[dict[str, Any]],
    raw_cells: list[dict[str, Any]],
) -> bool:
    """True when a line continues the previous row's multi-line cells.

    A dense table without horizontal rules (for example a coefficient table)
    has text in every column on every line, so it must stay one row per line.
    A wrapped cell has at least one empty column that held text in the row
    above.
    """
    has_empty = False
    for raw in raw_cells:
        if not raw["text"]:
            has_empty = True
            continue
        covered = any(
            cell["start_col"] <= raw["start_col"] <= cell["end_col"] and cell["text"]
            for cell in previous_cells
        )
        if not covered:
            return False
    return has_empty


def _is_full_width_rowspan_continuation(
    previous_cells: list[dict[str, Any]],
    raw_cells: list[dict[str, Any]],
    ncols: int,
) -> bool:
    """True for an empty line that is another visual row of a full-width cell.

    A rowspan that covers every column has no horizontal segment to anchor the
    merge, so the renderer omits the separator. The following visual line is
    then an empty full-width cell. Counting it as a rowspan (instead of
    flattening it into the previous row) recovers the span while keeping the
    text in the first visual row.
    """
    if len(previous_cells) != 1:
        return False
    cell = previous_cells[0]
    if cell["start_col"] != 0 or cell["end_col"] != ncols - 1:
        return False
    return (
        len(raw_cells) == 1
        and raw_cells[0]["start_col"] == 0
        and raw_cells[0]["end_col"] == ncols - 1
        and not raw_cells[0]["text"]
    )


def _parse_grid(lines: list[str]) -> list[dict[str, Any]] | None:
    ranges = _column_ranges(lines)
    if ranges is None:
        return None
    content_indices = [
        index for index, line in enumerate(lines) if _is_content_line(line)
    ]
    if not content_indices:
        return None

    # grid[row][column] -> cell dict, used to extend rowspans.
    grid: list[dict[int, dict[str, Any]]] = []
    rows: list[dict[str, Any]] = []
    for row_index, line_index in enumerate(content_indices):
        separator = _separator_before(lines, line_index)
        if separator is None and rows:
            # No horizontal rule before this line: it may be a second visual
            # line of the previous row's cells.
            previous_cells = rows[-1]["cells"]
            raw_cells = _row_cells(lines[line_index], ranges)
            if _is_full_width_rowspan_continuation(
                previous_cells, raw_cells, len(ranges)
            ):
                previous_cells[0]["rowspan"] += 1
                continue
            if _is_continuation(previous_cells, raw_cells):
                for raw in raw_cells:
                    if not raw["text"]:
                        continue
                    for cell in previous_cells:
                        if (
                            cell["start_col"] <= raw["start_col"]
                            and raw["end_col"] <= cell["end_col"]
                        ):
                            cell["text"] = f"{cell['text']} {raw['text']}".strip()
                            break
                continue
        previous = grid[-1] if grid else {}
        occupied: set[int] = set()
        extended: set[int] = set()

        for column, (start, end) in enumerate(ranges):
            cell = previous.get(column)
            if cell is None or _has_horizontal(separator, start, end):
                continue
            occupied.add(column)
            marker = id(cell)
            if marker not in extended:
                cell["rowspan"] += 1
                extended.add(marker)

        # Keep rowspan cells in the grid for every row they cover. Without
        # this, a rowspan that lasts more than two rows stops extending after
        # the first continuation row.
        current: dict[int, dict[str, Any]] = {
            column: previous[column]
            for column in occupied
            if column in previous
        }
        row_cells: list[dict[str, Any]] = []
        for raw in _row_cells(lines[line_index], ranges):
            free = [
                column
                for column in range(raw["start_col"], raw["end_col"] + 1)
                if column not in occupied
            ]
            if not free:
                continue
            for group in _contiguous(free):
                cell = {
                    "text": raw["text"],
                    "colspan": len(group),
                    "rowspan": 1,
                    "start_col": group[0],
                    "end_col": group[-1],
                }
                row_cells.append(cell)
                for column in group:
                    current[column] = cell

        grid.append(current)
        rows.append({
            "cells": row_cells,
            "header": len(rows) == 0 and len(content_indices) > 1,
        })
    return rows


def _parse_rectangular(lines: list[str]) -> list[dict[str, Any]] | None:
    rows: list[dict[str, Any]] = []
    for line in lines:
        if not any(char in line for char in "┃│║"):
            continue
        parts = _VERTICAL_RE.split(line)
        if parts and not parts[0].strip(_CELL_TRIM):
            parts = parts[1:]
        if parts and not parts[-1].strip(_CELL_TRIM):
            parts = parts[:-1]
        cells = [_clean_cell(part) for part in parts]
        if not any(cells):
            continue
        rows.append({
            "cells": [
                {"text": text, "colspan": 1, "rowspan": 1}
                for text in cells
            ],
        })
    if not rows:
        return None
    for index, row in enumerate(rows):
        row["header"] = index == 0 and len(rows) > 1
    return rows


def parse_table(lines: list[str]) -> dict[str, Any] | None:
    lengths = [len(line.rstrip()) for line in lines if line.strip()]
    # Tables padded by display width (Korean text is two columns wide) have
    # different codepoint lengths per line. Codepoint-aligned tables do not.
    codepoint_aligned = bool(lengths) and max(lengths) - min(lengths) <= 1
    source = lines if codepoint_aligned else [_expand_line(line) for line in lines]
    rows = _parse_grid(source)
    if rows is None:
        rows = _parse_rectangular(source)
    if not rows:
        return None
    return {"type": "table", "rows": rows}


def parse_annex_blocks(text: str) -> list[dict[str, Any]]:
    """Split annex text into paragraph and table blocks in document order."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[dict[str, Any]] = []
    table_lines: list[str] = []

    def flush_table() -> None:
        nonlocal table_lines
        if table_lines:
            table = parse_table(table_lines)
            if table is not None:
                blocks.append(table)
            table_lines = []

    for line in lines:
        if is_table_line(line):
            table_lines.append(line)
            continue
        if not line.strip():
            # Raw eflaw annex text inserts blank lines between every table
            # row. Do not let those blanks split one table into many.
            continue
        flush_table()
        blocks.append({"type": "p", "text": line.strip()})
    flush_table()
    return blocks
