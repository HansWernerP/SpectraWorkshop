"""User preferences (Edit > Preferences), stored with QSettings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd
from PySide6.QtCore import QSettings

from spectra_workshop.core.column_types import ColumnType
from spectra_workshop.core.formats import parse_date_format, parse_number_format

# Always first, in this order: they are not part of the free order.
FIXED_GROUPS = (ColumnType.SAMPLE_ID, ColumnType.IGNORED, ColumnType.SPECTRA)
DEFAULT_GROUP_ORDER = (ColumnType.DATETIME, ColumnType.REFERENCE, ColumnType.ESTIMATE,
                       ColumnType.MD_VALUE, ColumnType.CATEGORY)
DEFAULT_SPECTRA_VIEW = "collapsed"
DEFAULT_HIDDEN_COLUMNS = ("Client Code", "Product Code")
# Display formats per column group (see formats.py for the syntax).
DEFAULT_FORMATS = {
    ColumnType.DATETIME: "YYYY-MM-DD HH:mm",
    ColumnType.REFERENCE: "#0.##",
    ColumnType.ESTIMATE: "#0.##",
    ColumnType.MD_VALUE: "#0.##",
}
FORMATTED_GROUPS = tuple(DEFAULT_FORMATS)

_KEY_ORDER = "dataset/group_order"
_KEY_VIEW = "dataset/spectra_view"
_KEY_HIDDEN = "dataset/hidden_columns"
_KEY_FORMAT = "dataset/format/"


@dataclass
class DataSetPreferences:
    group_order: list[ColumnType] = field(default_factory=lambda: list(DEFAULT_GROUP_ORDER))
    spectra_view: str = DEFAULT_SPECTRA_VIEW
    hidden_columns: list[str] = field(default_factory=lambda: list(DEFAULT_HIDDEN_COLUMNS))
    formats: dict[ColumnType, str] = field(default_factory=lambda: dict(DEFAULT_FORMATS))

    def column_formats(self) -> dict:
        """Group -> parsed format (NumberFormat or DateFormat) for the table model."""
        return {g: parse_format(g, f) for g, f in self.formats.items()}


def parse_format(group: ColumnType, pattern: str):
    """Parsed format of a group's pattern; None if the pattern is not valid."""
    return parse_date_format(pattern) if group == ColumnType.DATETIME else parse_number_format(pattern)


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value else []
    return [str(v) for v in value]


def load_preferences(settings: QSettings | None = None) -> DataSetPreferences:
    settings = settings or QSettings()
    prefs = DataSetPreferences()
    names = _as_list(settings.value(_KEY_ORDER))
    order = [ColumnType[n] for n in names if n in ColumnType.__members__
             and ColumnType[n] in DEFAULT_GROUP_ORDER]
    # Keep a stored order but add groups it does not know (and drop duplicates).
    order = list(dict.fromkeys(order))
    prefs.group_order = order + [g for g in DEFAULT_GROUP_ORDER if g not in order]
    view = settings.value(_KEY_VIEW)
    if view in ("expanded", "collapsed", "hidden"):
        prefs.spectra_view = view
    if settings.contains(_KEY_HIDDEN):
        prefs.hidden_columns = [n for n in _as_list(settings.value(_KEY_HIDDEN)) if n.strip()]
    for group in FORMATTED_GROUPS:
        pattern = settings.value(_KEY_FORMAT + group.name)
        if isinstance(pattern, str) and parse_format(group, pattern) is not None:
            prefs.formats[group] = pattern
    return prefs


def save_preferences(prefs: DataSetPreferences, settings: QSettings | None = None) -> None:
    settings = settings or QSettings()
    settings.setValue(_KEY_ORDER, [g.name for g in prefs.group_order])
    settings.setValue(_KEY_VIEW, prefs.spectra_view)
    # An empty list is stored as an empty string so that it is not read back as "not set".
    settings.setValue(_KEY_HIDDEN, list(prefs.hidden_columns) or "")
    for group, pattern in prefs.formats.items():
        settings.setValue(_KEY_FORMAT + group.name, pattern)


def order_columns(df: pd.DataFrame, types: list[ColumnType],
                  group_order: list[ColumnType]) -> tuple[pd.DataFrame, list[ColumnType]]:
    """Sort the columns by group: Sample ID, Ignored, Spectra, then group_order.

    Columns of one group keep their order. The spectra stay one adjacent block.
    """
    rank = {g: i for i, g in enumerate(list(FIXED_GROUPS) + list(group_order))}
    positions = sorted(range(len(types)), key=lambda i: (rank.get(types[i], len(rank)), i))
    if positions == list(range(len(types))):
        return df, types
    attrs = dict(df.attrs)
    df = df.iloc[:, positions].copy()
    df.attrs = attrs
    return df, [types[i] for i in positions]


def _name_pattern(pattern: str) -> re.Pattern:
    """Wildcards as in Select > By Sample Infos: * any text, ? one character, # one digit."""
    parts = []
    for ch in pattern.strip():
        parts.append({"*": ".*", "?": ".", "#": r"\d"}.get(ch, re.escape(ch)))
    return re.compile("".join(parts), re.IGNORECASE)


def matches_hidden(name, patterns: list[str]) -> bool:
    """True if a column name matches one of the hidden-column entries (case and outer spaces ignored)."""
    text = str(name).strip()
    return any(_name_pattern(p).fullmatch(text) for p in patterns if p.strip())
