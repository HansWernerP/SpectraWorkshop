"""Classification of imported table columns into groups (types)."""

from __future__ import annotations

import warnings
from enum import Enum

import pandas as pd

SAMPLE_ID_NAME = "Sample ID"
# DataFrame.attrs key: column names that an importer marks as reference values
# (e.g. the ##CONCENTRATIONS entries of a JCAMP-DX file).
REFERENCE_COLUMNS_ATTR = "reference_columns"
# Same for predicted values (e.g. the constituents of a WinISI .chk file).
ESTIMATE_COLUMNS_ATTR = "estimate_columns"
# Same for Mahalanobis distances (e.g. Global H / Neighborhood H of a WinISI .anl file).
MD_VALUE_COLUMNS_ATTR = "md_value_columns"
# File header information of the import (dict: field name -> value), shown in Properties.
FILE_HEADER_ATTR = "file_header"
# Columns of the fixed "Ignored" group (e.g. the WinISI delete flag): True = sample not used.
IGNORED_COLUMNS_ATTR = "ignored_columns"
# Explicit groups (dict: column name -> ColumnType member name), e.g. restored from Excel.
COLUMN_GROUPS_ATTR = "column_groups"
# Columns hidden in the table (list of names), e.g. restored from Excel.
HIDDEN_COLUMNS_ATTR = "hidden_columns"
# Spectra view of the table ("expanded", "collapsed" or "hidden"), e.g. restored from Excel.
SPECTRA_VIEW_ATTR = "spectra_view"
# Original source of the data (dict: "file", "format", optional "folder"); kept across
# Excel round trips.
SOURCE_ATTR = "source"
# Window title of the table, e.g. restored from an Excel project.
TITLE_ATTR = "title"
# Raw bytes of a WinISI file (dict: "header" hex, "samples" list of hex), needed to write
# a WinISI file again with all fields this program does not show.
WINISI_RAW_ATTR = "winisi_raw"


# The spectra of a row as one text ("collapsed" view and Excel files).
COLLAPSED_SEPARATOR = ","
COLLAPSED_HEADER = "Spectra"


class ColumnType(Enum):
    """Column group: (display name, light background color)."""

    SAMPLE_ID = ("Sample ID", "#EED9A8")     # light golden brown
    SPECTRA = ("Spectra", "#D3E6FA")         # light blue
    DATETIME = ("Date/Time", "#E6DAF7")      # light violet
    REFERENCE = ("Reference Values", "#D4F2D4")  # light green
    ESTIMATE = ("Estimated Values", "#CFF4F4")   # light cyan
    MD_VALUE = ("MD Values", "#FBD6CB")      # light coral
    CATEGORY = ("Categorical", "#FFF5BA")    # light yellow
    IGNORED = ("Ignored", "#E4E4E4")         # light gray

    @property
    def label(self) -> str:
        return self.value[0]

    @property
    def color(self) -> str:
        return self.value[1]


def _is_numeric_header(name) -> bool:
    try:
        float(str(name).strip())
        return True
    except ValueError:
        return False


def _find_spectra(columns) -> tuple[int, int] | None:
    """Return (start, stop) of the first run of adjacent numeric headers (stop exclusive)."""
    start = None
    for i, name in enumerate(columns):
        if _is_numeric_header(name):
            if start is None:
                start = i
        elif start is not None:
            return start, i
    return (start, len(columns)) if start is not None else None


def _is_datetime_column(series: pd.Series) -> bool:
    """True if every non-empty value of a text column can be read as a date and/or time."""
    if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
        return False
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if values.empty:
        return False
    # Pure numbers would be accepted by to_datetime as timestamps; they are not dates.
    if pd.to_numeric(values, errors="coerce").notna().all():
        return False
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        parsed = pd.to_datetime(values, errors="coerce", format="mixed", dayfirst=True, utc=True)
    return bool(parsed.notna().all())


def classify_columns(df: pd.DataFrame) -> tuple[pd.DataFrame, list[ColumnType]]:
    """Assign a ColumnType to every column.

    May insert a new "Sample ID" column at the left (running numbers 1..n) when the
    spectra start in the first column. Returns the (possibly new) DataFrame and the
    list of types in column order.
    """
    spectra = _find_spectra(df.columns)
    reference_columns = set(df.attrs.get(REFERENCE_COLUMNS_ATTR, []))
    estimate_columns = set(df.attrs.get(ESTIMATE_COLUMNS_ATTR, []))
    md_value_columns = set(df.attrs.get(MD_VALUE_COLUMNS_ATTR, []))
    ignored_columns = set(df.attrs.get(IGNORED_COLUMNS_ATTR, []))
    explicit_groups = {name: ColumnType[g] for name, g in df.attrs.get(COLUMN_GROUPS_ATTR, {}).items()
                       if g in ColumnType.__members__ and g not in ("SAMPLE_ID", "SPECTRA")}

    if spectra is not None and spectra[0] == 0:
        df = df.copy()
        name = SAMPLE_ID_NAME
        while name in df.columns:
            name += "_"
        df.insert(0, name, range(1, len(df) + 1))
        spectra = (1, spectra[1] + 1)

    types: list[ColumnType | None] = [None] * df.shape[1]
    if spectra is not None:
        for i in range(*spectra):
            types[i] = ColumnType.SPECTRA
    # The first column is the Sample ID (inserted above if the spectra started at column 1).
    if df.shape[1] > 0 and types[0] is None:
        types[0] = ColumnType.SAMPLE_ID

    for i, name in enumerate(df.columns):
        if types[i] is not None:
            continue
        text = str(name).strip()
        if name in explicit_groups:
            types[i] = explicit_groups[name]
        elif name in ignored_columns:
            types[i] = ColumnType.IGNORED
        elif name in reference_columns and not text.endswith("(NIR)"):
            # Importer marked it as reference value; an explicit "(NIR)" still means estimate.
            types[i] = ColumnType.REFERENCE
        elif name in estimate_columns:
            types[i] = ColumnType.ESTIMATE
        elif name in md_value_columns:
            types[i] = ColumnType.MD_VALUE
        elif _is_datetime_column(df.iloc[:, i]):
            types[i] = ColumnType.DATETIME
        elif text.endswith("(LAB)"):
            types[i] = ColumnType.REFERENCE
        elif text.endswith("(NIR)"):
            types[i] = ColumnType.ESTIMATE
        elif "MD value" in text:
            types[i] = ColumnType.MD_VALUE
        else:
            types[i] = ColumnType.CATEGORY

    return df, types  # type: ignore[return-value]
