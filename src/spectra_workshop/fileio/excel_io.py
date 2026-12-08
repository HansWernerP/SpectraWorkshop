"""Excel export and import (*.xlsx); also used for projects (all open tables in one file).

Every table is one sheet. A sheet written by this program can be read back without
losing anything the program knows about the data:

    header row    column names; the fill color of a header cell is the column group.
    rows          one row per sample. Rows of ignored samples are struck through (the
                  "Ignored" column itself is not written).
    spectra       either "expanded" (one column per data point) or "collapsed" (one text
                  cell per row, values separated by commas; long spectra continue in
                  "Spectra (2)", "Spectra (3)", ... because an Excel cell holds at most
                  32767 characters).
    hidden        columns hidden in the program are hidden in Excel too.
    cell A1       its comment holds the file information as JSON ("Field": value), e.g.
                  {"Title": ..., "File": ..., "Folder": ..., "File ID": ..., "Range": ...}.
                  The spectra axis follows from Range and No. Data Points; only when that
                  does not give the exact column names, "Spectra Axis" lists them.

Sheets without such a comment (other Excel files) are read as plain tables.
"""

from __future__ import annotations

import json
import math
import posixpath
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from spectra_workshop.core.column_types import (
    COLUMN_GROUPS_ATTR,
    FILE_HEADER_ATTR,
    HIDDEN_COLUMNS_ATTR,
    IGNORED_COLUMNS_ATTR,
    SOURCE_ATTR,
    SPECTRA_VIEW_ATTR,
    TITLE_ATTR,
    ColumnType,
)
from spectra_workshop.core.column_types import COLLAPSED_HEADER, COLLAPSED_SEPARATOR

FORMAT_MARK = "SpectraWorkshop"
LEGACY_FORMAT_MARKS = ("Data Viewer",)  # files of the earlier program name
FORMAT_VERSION = 2

LAYOUT_COLLAPSED = "collapsed"
LAYOUT_EXPANDED = "expanded"

EXCEL_MAX_COLUMNS = 16384
CELL_TEXT_LIMIT = 32000  # Excel allows 32767 characters per cell; keep a margin

IGNORED_COLUMN = "Ignored"  # name of the restored ignored column

# JSON fields (besides the file header fields of the source)
F_FORMAT = "Format"
F_VERSION = "Version"
F_TITLE = "Title"
F_FILE = "File"
F_FOLDER = "Folder"
F_SOURCE_FORMAT = "Source Format"
F_ROWS = "Rows"
F_SAMPLES = "Samples"
F_IGNORED = "Ignored"
F_RANGE = "Range"
F_POINTS = "No. Data Points"
F_VIEW = "Spectra View"
F_LAYOUT = "Spectra Layout"
F_AXIS = "Spectra Axis"
_OWN_FIELDS = {F_FORMAT, F_VERSION, F_TITLE, F_FILE, F_FOLDER, F_SOURCE_FORMAT, F_ROWS,
               F_SAMPLES, F_IGNORED, F_RANGE, F_POINTS, F_VIEW, F_LAYOUT, F_AXIS}

_THIN = Side(style="thin", color="A0A0A0")
_HEADER_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_BOLD = Font(bold=True)
_STRIKE = Font(strike=True)
# Excel stores no data types. Integer columns get the number format "0" (looks the same
# as "General"), empty cells of number columns the format "0.00", so both come back as before.
INT_FORMAT = "0"
EMPTY_NUMBER_FORMAT = "0.00"
_COLOR_TO_TYPE = {t.color.lstrip("#").upper(): t for t in ColumnType}

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_NS_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"


# ------------------------------------------------------------------ helpers
def _excel_value(value):
    """Python value Excel can store; missing values become empty cells."""
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    if value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, str):
        return value or None
    if isinstance(value, (bool, int, float, datetime, date, time)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _json_value(value):
    if isinstance(value, str):
        return value
    value = _excel_value(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    return value


def _split_text(parts: list[str], limit: int = CELL_TEXT_LIMIT) -> list[str]:
    """Join values with commas into pieces of at most `limit` characters."""
    chunks, current, length = [], [], 0
    for part in parts:
        extra = len(part) + (1 if current else 0)
        if current and length + extra > limit:
            chunks.append(COLLAPSED_SEPARATOR.join(current))
            current, length = [], 0
            extra = len(part)
        current.append(part)
        length += extra
    if current or not chunks:
        chunks.append(COLLAPSED_SEPARATOR.join(current))
    return chunks


def _collapsed_header(n: int) -> str:
    return COLLAPSED_HEADER if n == 1 else f"{COLLAPSED_HEADER} ({n})"


def _header_cell(ws, value, color: str | None):
    cell = WriteOnlyCell(ws, value=value)
    cell.font = _BOLD
    cell.border = _HEADER_BORDER
    cell.alignment = Alignment(horizontal="center", vertical="center")
    if color:
        cell.fill = PatternFill("solid", start_color=color.lstrip("#").upper())
    return cell


def _numeric_name(name) -> float | None:
    try:
        return float(str(name).strip())
    except ValueError:
        return None


def _format_number(value: float) -> str:
    """Same text as the column names / Range in the program: 950.0 -> '950'."""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


_RANGE_RE = re.compile(r"^\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*-\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)")


def axis_from_range(range_text: str, points: int) -> list[str] | None:
    """Spectra column names from a Range text "first-last, step" and the number of points."""
    match = _RANGE_RE.match(str(range_text or ""))
    if not match or points < 1:
        return None
    first, last = float(match.group(1)), float(match.group(2))
    if points == 1:
        return [_format_number(first)]
    step = (last - first) / (points - 1)
    return [_format_number(round(first + k * step, 6)) for k in range(points)]


def sheet_name(title: str, used: set[str]) -> str:
    """Valid, unique Excel sheet name (max. 31 characters, no []:*?/\\)."""
    name = re.sub(r"[\[\]:*?/\\]", "_", str(title)).strip().strip("'") or "Sheet"
    name = name[:31]
    candidate, n = name, 2
    while candidate.lower() in used:
        suffix = f" ({n})"
        candidate = name[:31 - len(suffix)] + suffix
        n += 1
    used.add(candidate.lower())
    return candidate


def _ignored_column(window) -> int | None:
    for col, col_type in enumerate(window.column_types):
        if col_type == ColumnType.IGNORED and pd.api.types.is_bool_dtype(window.df.dtypes.iloc[col]):
            return col
    return None


def table_fits_expanded(window) -> bool:
    return window.df.shape[1] <= EXCEL_MAX_COLUMNS


# ------------------------------------------------------------------- export
def _file_info(window, layout: str, n_rows: int, ignored: int | None) -> dict:
    source = window.source
    info: dict[str, object] = {
        F_FORMAT: FORMAT_MARK,
        F_VERSION: FORMAT_VERSION,
        F_TITLE: window.windowTitle(),
        F_FILE: source.get("file", window.source_path.name),
        F_FOLDER: str(window.source_path.parent),
        F_SOURCE_FORMAT: source.get("format", ""),
    }
    for name, value in window.file_header.items():
        if name in _OWN_FIELDS:
            continue
        info[name] = [_json_value(v) for v in value] if isinstance(value, (list, tuple)) \
            else _json_value(value)
    info[F_SAMPLES if window.file_header else F_ROWS] = n_rows
    if ignored is not None:
        info[F_IGNORED] = ignored
    axis = window.spectral_axis()
    if axis is not None:
        info[F_RANGE] = axis.range_text()
        info[F_POINTS] = axis.points
        info[F_VIEW] = window.spectra_view
        info[F_LAYOUT] = layout
        start, stop = window.model.spectra_range
        names = [str(n) for n in window.df.columns[start:stop]]
        if axis_from_range(info[F_RANGE], axis.points) != names:
            info[F_AXIS] = names
    return info


def _write_sheet(wb: Workbook, title: str, window, layout: str) -> None:
    df: pd.DataFrame = window.df
    types: list[ColumnType] = window.column_types
    model = window.model
    spectra = model.spectra_range
    if spectra is None:
        layout = LAYOUT_EXPANDED  # nothing to collapse
    elif layout == LAYOUT_EXPANDED and not table_fits_expanded(window):
        layout = LAYOUT_COLLAPSED  # Excel has too few columns
    start, stop = spectra if spectra else (df.shape[1], df.shape[1])
    n_rows = df.shape[0]
    ignored_col = _ignored_column(window)
    ignored_rows = [model.is_row_ignored(r) for r in range(n_rows)]
    ignored = int(df.iloc[:, ignored_col].sum()) if ignored_col is not None else None

    # Columns written: (kind, index); kind "col" = DataFrame column, "chunk" = collapsed part.
    collapsed_chunks: list[list[str]] = []
    if layout == LAYOUT_COLLAPSED:
        collapsed_chunks = [_split_text(model.collapsed_text(r).split(COLLAPSED_SEPARATOR))
                            for r in range(n_rows)]
    n_chunks = max((len(c) for c in collapsed_chunks), default=1)
    plan: list[tuple[str, int]] = []
    for i in range(df.shape[1]):
        if i == ignored_col:
            continue
        if start <= i < stop and layout == LAYOUT_COLLAPSED:
            if i == start:
                plan += [("chunk", n) for n in range(n_chunks)]
            continue
        plan.append(("col", i))

    ws = wb.create_sheet(title)
    ws.freeze_panes = "B2"
    header_row = []
    for c, (kind, i) in enumerate(plan, start=1):
        letter = get_column_letter(c)
        if kind == "chunk":
            header_row.append(_header_cell(ws, _collapsed_header(i + 1), ColumnType.SPECTRA.color))
            ws.column_dimensions[letter].width = 40
            continue
        name = df.columns[i]
        if start <= i < stop:
            number = _numeric_name(name)
            header_row.append(_header_cell(ws, number if number is not None else str(name),
                                           ColumnType.SPECTRA.color))
            ws.column_dimensions[letter].width = 10
        else:
            header_row.append(_header_cell(ws, str(name), types[i].color if types[i] else None))
            ws.column_dimensions[letter].width = max(10, min(40, len(str(name)) + 2))
        if window.is_column_hidden(i):
            ws.column_dimensions[letter].hidden = True

    info = _file_info(window, layout, n_rows, ignored)
    comment = Comment(json.dumps(info, ensure_ascii=False, indent=1), FORMAT_MARK)
    comment.width = 420
    comment.height = 320
    header_row[0].comment = comment
    ws.append(header_row)

    columns = {i: df.iloc[:, i].tolist() for kind, i in plan if kind == "col"}
    kinds = {}
    for i in columns:
        dtype = df.dtypes.iloc[i]
        if pd.api.types.is_bool_dtype(dtype):
            kinds[i] = "other"
        elif pd.api.types.is_integer_dtype(dtype):
            kinds[i] = "int"
        elif pd.api.types.is_float_dtype(dtype) and not start <= i < stop:
            kinds[i] = "float"
        else:
            kinds[i] = "other"
    for r in range(n_rows):
        strike = ignored_rows[r]
        row = []
        for kind, i in plan:
            if kind == "chunk":
                chunks = collapsed_chunks[r]
                value = chunks[i] if i < len(chunks) else None
                row.append(WriteOnlyCell(ws, value=value) if strike else value)
                continue
            value = _excel_value(columns[i][r])
            number_format = None
            if kinds[i] == "int":
                number_format = INT_FORMAT
            elif kinds[i] == "float" and value is None:
                number_format = EMPTY_NUMBER_FORMAT
            if number_format is None and not strike:
                row.append(value)
                continue
            cell = WriteOnlyCell(ws, value=value)
            if number_format:
                cell.number_format = number_format
            row.append(cell)
        if strike:  # struck through, as in the program
            for cell in row:
                cell.font = _STRIKE
        ws.append(row)


def write_workbook(path: Path, windows: list, layout: str = LAYOUT_COLLAPSED) -> None:
    """Write the tables of several DataWindows to one .xlsx file, one sheet per table."""
    if not windows:
        raise ValueError("There is no table to save.")
    wb = Workbook(write_only=True)
    used: set[str] = set()
    for window in windows:
        _write_sheet(wb, sheet_name(window.windowTitle(), used), window, layout)
    wb.save(path)


def write_excel(path: Path, window, layout: str = LAYOUT_COLLAPSED) -> None:
    """Write the table of one DataWindow to an .xlsx file."""
    write_workbook(path, [window], layout)


# ------------------------------------------------------------------- import
def _resolve(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _rels(zf: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """Relationships of a package part: id -> (type, resolved target)."""
    directory, name = posixpath.split(part)
    rels_name = posixpath.join(directory, "_rels", name + ".rels")
    if rels_name not in zf.namelist():
        return {}
    root = ElementTree.fromstring(zf.read(rels_name))
    return {r.get("Id"): (r.get("Type", ""), _resolve(directory, r.get("Target", "")))
            for r in root.iter(_NS_PKG + "Relationship")}


def _sheet_extras(path: Path) -> dict[str, tuple[str | None, set[int]]]:
    """Per sheet name: (comment text of A1, 0-based indices of hidden columns).

    openpyxl's fast read-only mode skips both, so they are read from the file directly.
    """
    result: dict[str, tuple[str | None, set[int]]] = {}
    with zipfile.ZipFile(path) as zf:
        workbook = "xl/workbook.xml"
        rels = _rels(zf, workbook)
        root = ElementTree.fromstring(zf.read(workbook))
        for sheet in root.iter(_NS + "sheet"):
            rel = rels.get(sheet.get(_NS_R + "id"))
            if rel is None or rel[1] not in zf.namelist():
                continue
            part = rel[1]
            hidden: set[int] = set()
            with zf.open(part) as fh:
                for _, elem in ElementTree.iterparse(fh, events=("start",)):
                    if elem.tag == _NS + "col" and elem.get("hidden") in ("1", "true"):
                        hidden.update(range(int(elem.get("min")) - 1, int(elem.get("max"))))
                    elif elem.tag == _NS + "sheetData":
                        break  # column definitions come before the cells
            comment = None
            for rel_type, target in _rels(zf, part).values():
                if rel_type.endswith("/comments") and target in zf.namelist():
                    croot = ElementTree.fromstring(zf.read(target))
                    for c in croot.iter(_NS + "comment"):
                        if c.get("ref") == "A1":
                            comment = "".join(t.text or "" for t in c.iter(_NS + "t"))
                            break
            result[sheet.get("name")] = (comment, hidden)
    return result


def _parse_info(comment: str | None) -> dict | None:
    if not comment:
        return None
    text = comment[comment.find("{"):] if "{" in comment else ""
    try:
        info = json.loads(text)
    except ValueError:
        return None
    return info if isinstance(info, dict) and info.get(F_FORMAT) in (FORMAT_MARK, *LEGACY_FORMAT_MARKS) else None


def _column_name(value, n: int) -> str:
    if value is None:
        return f"Column {n}"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _unique(names: list[str]) -> list[str]:
    seen, result = set(), []
    for name in names:
        while name in seen:
            name += "_"
        seen.add(name)
        result.append(name)
    return result


def _series(values: list, name: str, formats: list | None = None) -> pd.Series:
    """Column with the data type the values suggest (Excel stores no data types).

    `formats` (number formats of the cells, files of this program only) tell integer
    columns and empty number columns apart; without them whole numbers stay integers.
    """
    present = [v for v in values if v is not None and not (isinstance(v, str) and v == "")]
    if present and all(isinstance(v, bool) for v in present):
        return pd.Series([bool(v) if v is not None else False for v in values], name=name, dtype=bool)
    if present and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        integer = len(present) == len(values) and all(isinstance(v, int) for v in present)
        if integer and formats is not None:
            integer = all(f == INT_FORMAT for f in formats)
        if integer:
            return pd.Series(values, name=name, dtype="int64")
        return pd.Series([np.nan if v is None else float(v) for v in values], name=name, dtype=float)
    if present and all(isinstance(v, (datetime, date)) for v in present):
        return pd.Series(pd.to_datetime(values, errors="coerce"), name=name)
    if not present and formats and all(f == EMPTY_NUMBER_FORMAT for f in formats):
        return pd.Series(np.nan, index=range(len(values)), name=name, dtype=float)
    return pd.Series(["" if v is None else str(v) for v in values], name=name)


def _plain_frame(rows: list[tuple]) -> pd.DataFrame:
    """Sheet of another program: first row = header, types guessed per column."""
    header = list(rows[0]) if rows else []
    while header and header[-1] is None:
        header.pop()
    names = _unique([_column_name(h, n) for n, h in enumerate(header, start=1)])
    body = [list(r[:len(names)]) + [None] * (len(names) - len(r)) for r in rows[1:]]
    return pd.DataFrame({name: _series([row[k] for row in body], name)
                         for k, name in enumerate(names)}, columns=names)


def _restore_frame(ws, info: dict, hidden_cols: set[int]) -> pd.DataFrame:
    values: list[list] = []
    formats: list[list] = []
    struck: list[bool] = []
    header_cells = None
    for cells in ws.iter_rows():
        if header_cells is None:
            header_cells = cells
            continue
        row = [c.value for c in cells]
        if all(v is None for v in row):
            continue
        values.append(row)
        formats.append([getattr(c, "number_format", None) for c in cells])
        first = next((c for c in cells if c.value is not None), None)
        struck.append(bool(first is not None and first.font is not None and first.font.strike))
    header_cells = header_cells or ()
    width = len(header_cells)
    while width and header_cells[width - 1].value is None:
        width -= 1
    rows = [r[:width] + [None] * (width - len(r)) for r in values]
    formats = [f[:width] + [None] * (width - len(f)) for f in formats]

    # Group of each column from the fill color of its header cell.
    groups: list[ColumnType | None] = []
    for cell in header_cells[:width]:
        rgb = None
        try:
            if cell.fill is not None and cell.fill.fill_type == "solid":
                rgb = cell.fill.fgColor.rgb
        except AttributeError:
            pass
        groups.append(_COLOR_TO_TYPE.get(str(rgb)[-6:].upper()) if isinstance(rgb, str) else None)

    spectra_idx = [i for i, g in enumerate(groups) if g == ColumnType.SPECTRA]
    s0, s1 = (spectra_idx[0], spectra_idx[-1] + 1) if spectra_idx else (width, width)
    points = int(info.get(F_POINTS) or 0)
    axis = info.get(F_AXIS) or axis_from_range(info.get(F_RANGE), points) or []
    axis = [str(a) for a in axis]
    layout = info.get(F_LAYOUT, LAYOUT_COLLAPSED)

    names = [_column_name(c.value, n) for n, c in enumerate(header_cells[:width], start=1)]
    pieces: list[pd.Series | pd.DataFrame] = []
    group_map: dict[str, str] = {}
    hidden: list[str] = []
    for i in range(width):
        if s0 <= i < s1:
            if i == s0 and axis:
                if layout == LAYOUT_COLLAPSED:
                    matrix = np.full((len(rows), len(axis)), np.nan)
                    for k, row in enumerate(rows):
                        text = COLLAPSED_SEPARATOR.join(str(v) for v in row[s0:s1] if v not in (None, ""))
                        parts = [float(v) if v.strip() else np.nan
                                 for v in text.split(COLLAPSED_SEPARATOR)] if text else []
                        n = min(len(parts), len(axis))
                        matrix[k, :n] = parts[:n]
                else:
                    matrix = np.array([[np.nan if v is None else float(v) for v in row[s0:s1]]
                                       for row in rows], dtype=float).reshape(len(rows), s1 - s0)
                    if matrix.shape[1] != len(axis):
                        axis = names[s0:s1]
                spectra_df = pd.DataFrame(matrix, columns=axis[:matrix.shape[1]])
                pieces.append(spectra_df)
                if layout != LAYOUT_COLLAPSED:
                    hidden += [axis[k] for k in range(s1 - s0) if s0 + k in hidden_cols]
            continue
        pieces.append(_series([row[i] for row in rows], names[i], [f[i] for f in formats]))
        if groups[i] is not None:
            group_map[names[i]] = groups[i].name
        if i in hidden_cols:
            hidden.append(names[i])

    df = pd.concat(pieces, axis=1) if pieces else pd.DataFrame(index=range(len(rows)))

    if F_IGNORED in info:  # the ignored flags are the struck-through rows
        df.insert(min(1, df.shape[1]), IGNORED_COLUMN, pd.Series(struck, dtype=bool))
        df.attrs[IGNORED_COLUMNS_ATTR] = [IGNORED_COLUMN]

    header = {k: v for k, v in info.items() if k not in _OWN_FIELDS}
    df.attrs[FILE_HEADER_ATTR] = header
    df.attrs[COLUMN_GROUPS_ATTR] = group_map
    df.attrs[HIDDEN_COLUMNS_ATTR] = hidden
    if info.get(F_VIEW):
        df.attrs[SPECTRA_VIEW_ATTR] = str(info[F_VIEW])
    source = {"file": str(info.get(F_FILE) or ""), "format": str(info.get(F_SOURCE_FORMAT) or "Excel")}
    if info.get(F_FOLDER):
        source["folder"] = str(info[F_FOLDER])
    df.attrs[SOURCE_ATTR] = source
    if info.get(F_TITLE):
        df.attrs[TITLE_ATTR] = str(info[F_TITLE])
    return df


def read_excel_file(path: Path) -> list[pd.DataFrame]:
    """Read all sheets of an .xlsx file; sheets written by this program are restored completely."""
    path = Path(path)
    extras = _sheet_extras(path)
    frames: list[pd.DataFrame] = []
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for name in wb.sheetnames:
            ws = wb[name]
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            comment, hidden_cols = extras.get(name, (None, set()))
            info = _parse_info(comment)
            if info is not None:
                frames.append(_restore_frame(ws, info, hidden_cols))
                continue
            rows = [tuple(r) for r in ws.iter_rows(values_only=True) if any(v is not None for v in r)]
            if not rows:
                continue
            df = _plain_frame(rows)
            df.attrs[SOURCE_ATTR] = {"file": path.name, "format": "Excel"}
            if len(wb.sheetnames) > 1:
                df.attrs[TITLE_ATTR] = f"{path.name} - {name}"
            frames.append(df)
    finally:
        wb.close()
    if not frames:
        raise ValueError("The workbook contains no data.")
    return frames
