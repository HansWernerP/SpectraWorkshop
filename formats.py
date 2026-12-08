"""Display formats of table columns (Edit > Preferences > Data Set).

Number formats (like Excel):
    0      digit, always shown          #0.##   -> 1234.5678 = 1234.57, 2.5 = 2.5, 3 = 3
    #      digit, only if needed        0.000   -> 2.5 = 2.500
    ,      thousands separator          #,##0.0 -> 1234.5 = 1,234.5
    E+00   scientific notation          0.00E+00 -> 1234.5 = 1.23E+03
Date/time formats:
    YYYY year, YY two-digit year, MM month, MMM month name, DD day,
    HH hour (00-23), mm minute, ss second; any other character is copied.
"""

from __future__ import annotations

import math
import re
import warnings
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import numpy as np
import pandas as pd

_NUMBER_RE = re.compile(r"^(?P<int>[#0,]*)(?:\.(?P<dec>[0#]*))?(?:(?P<e>[Ee][+-]?)(?P<exp>0+))?$")
_DATE_TOKEN_RE = re.compile(r"YYYY|yyyy|YY|yy|MMM|MM|DD|dd|HH|hh|mm|ss")


def parse_dates(values) -> pd.Series:
    """Values of a Date/Time column -> naive datetimes (NaT where not readable)."""
    series = pd.Series(values).reset_index(drop=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            dates = pd.to_datetime(series, errors="coerce", format="mixed", dayfirst=True)
        except (TypeError, ValueError):  # mixed time zones
            dates = pd.to_datetime(series, errors="coerce", format="mixed", dayfirst=True, utc=True)
        if not pd.api.types.is_datetime64_any_dtype(dates):
            dates = pd.to_datetime(dates, errors="coerce", utc=True)
    if dates.dt.tz is not None:
        dates = dates.dt.tz_localize(None)  # keep the wall clock time shown in the table
    return dates


# ----------------------------------------------------------------- numbers
@dataclass(frozen=True)
class NumberFormat:
    min_int: int     # integer digits always shown (leading zeros)
    group: bool      # thousands separator
    min_dec: int     # decimals always shown
    max_dec: int     # decimals at most
    exp_sign: str | None = None  # "E+", "E-", "E" ... None = no scientific notation
    exp_digits: int = 0

    def format(self, value) -> str:
        try:
            x = float(value)
        except (TypeError, ValueError):
            return "" if value is None else str(value)
        if math.isnan(x):
            return ""
        if math.isinf(x):
            return str(x)
        if self.exp_sign is not None:
            text = f"{abs(x):.{self.max_dec}E}"
            mantissa, exponent = text.split("E")
            mantissa = self._trim(mantissa)
            exp = int(exponent)
            sign = "-" if exp < 0 else ("+" if "+" in self.exp_sign else "")
            text = f"{mantissa}{self.exp_sign[0]}{sign}{abs(exp):0{self.exp_digits}d}"
            zero = float(mantissa.replace(",", "")) == 0
        else:
            sep = "," if self.group else ""
            try:  # round half up like Excel: 2.675 -> 2.68 (binary floats would give 2.67)
                rounded = Decimal(repr(abs(x))).quantize(Decimal(1).scaleb(-self.max_dec), rounding=ROUND_HALF_UP)
                text = f"{rounded:{sep}f}"
            except InvalidOperation:  # too many digits for the decimal context
                text = f"{abs(x):{sep}.{self.max_dec}f}"
            text = self._trim(text)
            zero = float(text.replace(",", "")) == 0
        return text if zero or x >= 0 else "-" + text

    def _trim(self, text: str) -> str:
        """Drop optional trailing zeros of the decimals; pad/drop the integer zeros."""
        whole, _, dec = text.partition(".")
        while len(dec) > self.min_dec and dec.endswith("0"):
            dec = dec[:-1]
        digits = whole.replace(",", "")
        if len(digits) < self.min_int:
            whole = "0" * (self.min_int - len(digits)) + whole
        elif self.min_int == 0 and digits == "0" and dec:
            whole = ""  # "#.##": 0.5 -> .5
        return f"{whole}.{dec}" if dec else (whole or "0")


def parse_number_format(pattern: str) -> NumberFormat | None:
    """'#0.##' -> NumberFormat; None if the pattern is not a valid number format."""
    m = _NUMBER_RE.match(pattern.strip())
    if not m or not (m.group("int") or m.group("dec")):
        return None
    whole, dec = m.group("int") or "", m.group("dec") or ""
    if "#" in dec and dec.index("#") < len(dec.rstrip("#")):
        return None  # "0.#0": a fixed digit after an optional one
    return NumberFormat(
        min_int=whole.count("0"), group="," in whole,
        min_dec=dec.count("0"), max_dec=len(dec),
        exp_sign=m.group("e"), exp_digits=len(m.group("exp") or ""),
    )


# --------------------------------------------------------------- date/time
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_DATE_PARTS = {
    "YYYY": lambda t: f"{t.year:04d}", "yyyy": lambda t: f"{t.year:04d}",
    "YY": lambda t: f"{t.year % 100:02d}", "yy": lambda t: f"{t.year % 100:02d}",
    "MMM": lambda t: _MONTHS[t.month - 1], "MM": lambda t: f"{t.month:02d}",
    "DD": lambda t: f"{t.day:02d}", "dd": lambda t: f"{t.day:02d}",
    "HH": lambda t: f"{t.hour:02d}", "hh": lambda t: f"{t.hour:02d}",
    "mm": lambda t: f"{t.minute:02d}", "ss": lambda t: f"{t.second:02d}",
}


@dataclass(frozen=True)
class DateFormat:
    parts: tuple  # tokens of _DATE_PARTS or literal text

    def format(self, stamp) -> str:
        return "".join(_DATE_PARTS[p](stamp) if p in _DATE_PARTS else p for p in self.parts)


def parse_date_format(pattern: str) -> DateFormat | None:
    """'YYYY-MM-DD HH:mm' -> DateFormat; None without any date/time field."""
    parts, pos = [], 0
    for m in _DATE_TOKEN_RE.finditer(pattern):
        if m.start() > pos:
            parts.append(pattern[pos:m.start()])
        parts.append(m.group())
        pos = m.end()
    if pos < len(pattern):
        parts.append(pattern[pos:])
    if not any(p in _DATE_PARTS for p in parts):
        return None
    return DateFormat(tuple(parts))


# ------------------------------------------------------------------ columns
def format_column(values: np.ndarray, fmt: NumberFormat | DateFormat) -> list[str]:
    """Display texts of a whole column. Values that do not fit the format stay as they are."""
    def plain(v) -> str:
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            return ""
        return str(v)

    if isinstance(fmt, DateFormat):
        dates = parse_dates(values)
        return [plain(v) if d is pd.NaT or pd.isna(d) else fmt.format(d) for v, d in zip(values, dates)]
    out = []
    for v in values:
        if isinstance(v, (bool, np.bool_)):
            out.append(str(v))
            continue
        try:
            float(v)
        except (TypeError, ValueError):
            out.append(plain(v))
            continue
        out.append(fmt.format(v))
    return out
