"""Render an AKN ``table`` back to the box-drawing text used by 별표.

The statute reader stores annex tables as plain text with box-drawing
characters. ``kr2akn.statute.table`` recovers rows and spans from that
geometry. This module performs the inverse: it lays the cells out on a grid and
emits borders that the same parser reads back to the same rows, columns, and
merged cells.

Only the characters understood by :mod:`kr2akn.statute.table` are used. Text is
placed in the first column of a merged cell so that the parser's column slicing
never splits a word across a ``colspan`` boundary.
"""

from __future__ import annotations

import unicodedata
import xml.etree.ElementTree as ET
from typing import Any, Optional

from kr2akn.normalize import clean_text

# The parser rejects columns narrower than three display columns.
_MIN_WIDTH = 3

_Entry = tuple[int, int, dict[str, Any]]


def _display_width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(char) in ("W", "F", "A") else 1
        for char in text
    )


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _cell_text(cell: ET.Element) -> str:
    parts = [
        clean_text("".join(paragraph.itertext())) or ""
        for paragraph in cell
        if _local(paragraph.tag) == "p"
    ]
    return clean_text(" ".join(part for part in parts if part)) or ""


def _rows(table: ET.Element) -> list[list[dict[str, Any]]]:
    rows: list[list[dict[str, Any]]] = []
    for tr in table:
        if _local(tr.tag) != "tr":
            continue
        cells: list[dict[str, Any]] = []
        for cell in tr:
            if _local(cell.tag) not in {"td", "th"}:
                continue
            cells.append({
                "text": _cell_text(cell),
                "colspan": max(1, int(cell.get("colspan") or 1)),
                "rowspan": max(1, int(cell.get("rowspan") or 1)),
            })
        if cells:
            rows.append(cells)
    return rows


def _place(
    rows: list[list[dict[str, Any]]],
) -> tuple[list[tuple[int, int, dict[str, Any]]], int]:
    placements: list[tuple[int, int, dict[str, Any]]] = []
    occupied: set[tuple[int, int]] = set()
    ncols = 0
    for row_index, cells in enumerate(rows):
        column = 0
        for cell in cells:
            while (row_index, column) in occupied:
                column += 1
            for target_row in range(row_index, row_index + cell["rowspan"]):
                for target_column in range(column, column + cell["colspan"]):
                    occupied.add((target_row, target_column))
            placements.append((row_index, column, cell))
            column += cell["colspan"]
            ncols = max(ncols, column)
    return placements, ncols


def _grid(
    rows: list[list[dict[str, Any]]],
    placements: list[tuple[int, int, dict[str, Any]]],
    ncols: int,
) -> list[list[Optional[_Entry]]]:
    nrows = len(rows)
    grid: list[list[Optional[_Entry]]] = [[None] * ncols for _ in range(nrows)]
    for origin_row, origin_column, cell in placements:
        entry = (origin_row, origin_column, cell)
        for target_row in range(origin_row, min(origin_row + cell["rowspan"], nrows)):
            for target_column in range(
                origin_column, min(origin_column + cell["colspan"], ncols)
            ):
                grid[target_row][target_column] = entry
    return grid


def _widths(
    grid: list[list[Optional[_Entry]]],
    ncols: int,
) -> list[int]:
    widths = [_MIN_WIDTH] * ncols
    for row_index, row in enumerate(grid):
        for column, entry in enumerate(row):
            if entry is None:
                continue
            origin_row, origin_column, cell = entry
            if origin_row != row_index or origin_column != column:
                continue
            # A merged cell's full text lives in its first column, so that
            # column must be wide enough for the whole string.
            widths[column] = max(widths[column], _display_width(cell["text"]))
    return widths


def _pad(text: str, width: int) -> str:
    padding = width - _display_width(text)
    if padding <= 0:
        return text
    return text + " " * padding


def _span_width(widths: list[int], column: int, span: int) -> int:
    # Each omitted internal separator occupies two display columns.
    return sum(widths[column:column + span]) + (span - 1) * 2


def _border_segment(width: int) -> str:
    # ━ is an ambiguous-width character and expands to two display columns.
    return "━" * (width // 2) + (" " if width % 2 else "")


def _horizontal_segment(width: int) -> str:
    return "─" * (width // 2) + (" " if width % 2 else "")


def _content_line(
    grid: list[list[Optional[_Entry]]],
    widths: list[int],
    row_index: int,
) -> str:
    ncols = len(widths)
    parts: list[str] = []
    column = 0
    while column < ncols:
        entry = grid[row_index][column]
        if entry is None:
            span = 1
            text = ""
        else:
            origin_row, _origin_column, cell = entry
            span = min(cell["colspan"], ncols - column)
            text = cell["text"] if origin_row == row_index else ""
        parts.append("│")
        parts.append(_pad(text, _span_width(widths, column, span)))
        column += span
    parts.append("│")
    return "".join(parts)


def _separator_line(
    grid: list[list[Optional[_Entry]]],
    widths: list[int],
    row_index: int,
) -> Optional[str]:
    """Return the separator between ``row_index`` and the next row.

    ``None`` means every column continues through a rowspan and the line would
    carry no horizontal segment. The parser treats such a line as content, so
    it is omitted; the cells keep their text but the span is flattened.
    """
    ncols = len(widths)
    parts: list[str] = []
    has_horizontal = False
    column = 0
    while column < ncols:
        entry = grid[row_index][column]
        if entry is None:
            span = 1
        else:
            _origin_row, _origin_column, cell = entry
            span = min(cell["colspan"], ncols - column)
        parts.append("┠" if column == 0 else "╋")
        continues = (
            grid[row_index][column] is not None
            and grid[row_index][column] is grid[row_index + 1][column]
        )
        width = _span_width(widths, column, span)
        if continues:
            parts.append(" " * width)
        else:
            parts.append(_horizontal_segment(width))
            has_horizontal = True
        column += span
    parts.append("┨")
    return "".join(parts) if has_horizontal else None


def _border(widths: list[int], left: str, middle: str, right: str) -> str:
    return left + middle.join(_border_segment(width) for width in widths) + right


def render_table(table: ET.Element) -> list[str]:
    """Render an AKN ``table`` element as box-drawing lines."""
    rows = _rows(table)
    if not rows:
        return []
    placements, ncols = _place(rows)
    if ncols <= 0:
        return []
    grid = _grid(rows, placements, ncols)
    widths = _widths(grid, ncols)

    lines = [_border(widths, "┏", "┳", "┓")]
    for row_index in range(len(rows)):
        lines.append(_content_line(grid, widths, row_index))
        if row_index + 1 < len(rows):
            separator = _separator_line(grid, widths, row_index)
            if separator is not None:
                lines.append(separator)
    lines.append(_border(widths, "┗", "┷", "┛"))
    return lines
