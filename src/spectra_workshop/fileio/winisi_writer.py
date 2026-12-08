"""Writer for WinISI spectra files (*.nir, *.cal, *.chk) from any table with spectra.

Layout as written by WinISI / FILECONV (see winisi.py and WinISI1.5e/fileconv_py):

    0x000  128 bytes  main header (type, sample counts, points, constituents, date,
                      File ID, Master No., moisture basis flag)
    0x080  256 bytes  instrument block (model, Serial No., wavelength segments)
    0x180  512 bytes  constituent names (32 x 16 bytes)
    0x380  records    256 byte sample header, float32 spectrum padded to 128 bytes,
                      32 float32 constituent values
    end    16 bytes per record: index (sample number, record word, ignored flag)

Tables read directly from a WinISI file keep all bytes this program does not know (the
original header bytes are still in memory); everything shown in the table is written
from the table. Other tables (JCAMP-DX, CSV, Excel) get headers built from scratch,
like FILECONV does when it converts foreign files.
"""

from __future__ import annotations

import math
import re
import struct
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from spectra_workshop.core.column_types import WINISI_RAW_ATTR, ColumnType
from spectra_workshop.fileio.winisi import (
    AS_RECEIVED,
    DRY_MATTER,
    FILE_ID,
    HEADER_SIZE,
    HEADER_TEXT_FIELDS,
    INSTRUMENT_NAMES,
    INSTRUMENT_TYPE,
    LEGACY_AS_RECEIVED,
    MOISTURE_BASIS,
    UNKNOWN_INSTRUMENT,
    MASTER_NO,
    SERIAL_NO,
    _cstr,
    _date_time_text,
    _format_wavelength,
    _Instrument,
    _roundup128,
)


FILE_TYPES = {".nir": 1, ".cal": 2, ".chk": 3}
FILE_TYPE_NAMES = {1: "spectra file", 2: "spectra and lab values", 3: "spectra and predicted values"}
CONSTITUENT_GROUP = {1: None, 2: ColumnType.REFERENCE, 3: ColumnType.ESTIMATE}

MAX_CONSTITUENTS = 32
MAX_SEGMENTS = 7
FOREIGN_INSTRUMENT = 13  # "Infratec": what FILECONV uses for converted foreign data
MOISTURE_FLAG = 0x62     # main header word: lab values on an as received basis

# Sample header fields: column name -> (offset, size) for text, or offset for words.
NUMBER_SIZE = 0x0D
TEXT_FIELDS = {
    "Client Code": (0x14, 9),
    "Sample ID #1": (0x1D, 0x32),
    "Sample ID #2": (0x4F, 0x32),
    "Sample ID #3": (0x81, 0x32),
    "Operator": (0xB4, 0x20),
}


def _text_bytes(text: str, size: int) -> tuple[bytes, bool]:
    """Text as NUL padded cp1252 field (one byte kept for the NUL). True = truncated."""
    raw = str(text).encode("cp1252", errors="replace")
    cut = raw[:size - 1]
    return cut + b"\0" * (size - len(cut)), len(raw) > len(cut)


def _put_text(buf: bytearray, offset: int, size: int, text) -> bool:
    """Write a text field. A field that already holds this text is left as it is, so
    bytes behind the NUL of an original WinISI file stay unchanged."""
    text = "" if _missing(text) else str(text)
    if _cstr(bytes(buf[offset:offset + size])) == text.strip():
        return False
    data, truncated = _text_bytes(text, size)
    buf[offset:offset + size] = data
    return truncated


def _missing(value) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _dos_date(dt: datetime) -> int:
    if not 1980 <= dt.year <= 2107:
        return 0
    return ((dt.year - 1980) << 9) | (dt.month << 5) | dt.day


def _time_t(dt: datetime) -> int:
    try:
        return int(time.mktime(dt.timetuple())) & 0xFFFFFFFF
    except (OverflowError, ValueError):
        return 0


def _to_datetime(value) -> datetime | None:
    """Value of a date/time column as naive local time."""
    if _missing(value) or value == "":
        return None
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        try:
            ts = pd.to_datetime(str(value), dayfirst=True)
        except (TypeError, ValueError):
            return None
    if ts is pd.NaT or pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_convert(datetime.now().astimezone().tzinfo).tz_localize(None)
    return ts.to_pydatetime()


def _normalized(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower()).replace("systems", "system")


def _instrument_type(header: dict) -> int:
    value = header.get(INSTRUMENT_TYPE)
    if isinstance(value, (int, float)) and not _missing(value):
        return int(value)
    model = _normalized(str(header.get("Instrument Model", "")))
    for i, name in enumerate(INSTRUMENT_NAMES):
        if model and _normalized(name) == model:
            return i
    return FOREIGN_INSTRUMENT


# ------------------------------------------------------------- wavelengths
def _segments(xs: list[float]) -> list[tuple[float, float, int]]:
    """Split the axis into evenly spaced segments: (start, increment, points)."""
    segments = []
    i, n = 0, len(xs)
    while i < n:
        if i == n - 1:
            inc = segments[-1][1] if segments else 1.0
            segments.append((xs[i], inc, 1))
            break
        inc = xs[i + 1] - xs[i]
        tol = abs(inc) * 1e-4 + 1e-9
        j = i + 1
        while j + 1 < n and abs((xs[j + 1] - xs[j]) - inc) <= tol:
            j += 1
        count = j - i + 1
        inc = (xs[j] - xs[i]) / (count - 1)
        segments.append((xs[i], inc, count))
        i = j + 1
    return segments


_SEGMENT_RE = re.compile(r"^\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)-([-+]?[\d.]+(?:[eE][-+]?\d+)?),"
                         r"\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*\((\d+) points\)")


def _header_segments(header: dict, points: int) -> list[tuple[float, float, int]] | None:
    """Segments as shown in Properties ("400-1098, 2 (350 points)"), if they fit."""
    segments = []
    for line in header.get("Segments") or []:
        match = _SEGMENT_RE.match(str(line))
        if not match:
            return None
        segments.append((float(match.group(1)), float(match.group(3)), int(match.group(4))))
    if not segments or sum(s[2] for s in segments) != points:
        return None
    return segments


def _block(header: dict, segments: list[tuple[float, float, int]]) -> bytearray:
    raw = bytearray(0x100)
    struct.pack_into("<h", raw, 0, _instrument_type(header))
    raw[2:0x17] = _text_bytes(str(header.get("Instrument Model", "")), 0x15)[0]
    struct.pack_into("<h", raw, 0x20, len(segments))
    struct.pack_into("<h", raw, 0x4A, 1)  # equal spacing
    for k, (start, inc, count) in enumerate(segments):
        struct.pack_into("<h", raw, 0x22 + 2 * k, count)
        struct.pack_into("<f", raw, 0x4C + 4 * k, start)
        struct.pack_into("<f", raw, 0x68 + 4 * k, inc)
        struct.pack_into("<f", raw, 0x84 + 4 * k, start + inc * (count - 1))
    return raw


def _instrument_block(header: dict, names: list[str]) -> tuple[bytearray, bool]:
    """Instrument block for the spectra axis. True = the axis is reproduced exactly."""
    try:
        xs = [float(str(n).strip()) for n in names]
    except ValueError:
        raise ValueError("The spectra column names are not wavelengths (numbers).") from None
    wanted = [_format_wavelength(x) for x in xs]
    known = _header_segments(header, len(names))
    if known is not None and len(known) <= MAX_SEGMENTS:
        raw = _block(header, known)
        if _axis_names(raw, len(names)) == wanted:
            return raw, True
    segments = _segments(xs)
    if len(segments) > MAX_SEGMENTS:
        raise ValueError(f"The spectra axis is not evenly spaced: it would need {len(segments)} "
                         f"segments, WinISI allows at most {MAX_SEGMENTS}.")
    raw = _block(header, segments)
    return raw, _axis_names(raw, len(names)) == wanted


def _axis_names(inst_raw: bytes, points: int) -> list[str]:
    inst = _Instrument(bytes(inst_raw))
    return [_format_wavelength(inst.wavelength(i)) for i in range(points)]


# ------------------------------------------------------------------ export
def default_extension(window) -> str:
    types = set(window.column_types)
    if ColumnType.REFERENCE in types:
        return ".cal"
    if ColumnType.ESTIMATE in types:
        return ".chk"
    return ".nir"


def stored_as_received(window) -> bool | None:
    """Moisture basis of the lab values, if known (Properties: Moisture Basis)."""
    value = window.file_header.get(MOISTURE_BASIS)
    if value in (AS_RECEIVED, DRY_MATTER):
        return value == AS_RECEIVED
    value = window.file_header.get(LEGACY_AS_RECEIVED)
    return None if value is None else str(value).upper() == "YES"


def _raw_parts(window, n_rows: int) -> dict | None:
    """Original WinISI bytes, if the table was read directly from a WinISI spectra file."""
    raw = window.source_attrs.get(WINISI_RAW_ATTR)
    if not raw or len(raw.get("header", "")) != 2 * HEADER_SIZE:
        return None
    samples = raw.get("samples", [])
    if len(samples) != n_rows:
        return None
    return {"header": bytes.fromhex(raw["header"]), "samples": [bytes.fromhex(s) for s in samples],
            "tail": bytes.fromhex(raw.get("tail", ""))}


def _column(df: pd.DataFrame, name: str) -> list | None:
    if name in df.columns:
        return df[name].tolist()
    return None


def write_winisi(path: Path, window, as_received: bool | None = None) -> list[str]:
    """Write the table of a DataWindow as WinISI file. Returns warnings for the user."""
    path = Path(path)
    filetype = FILE_TYPES.get(path.suffix.lower())
    if filetype is None:
        raise ValueError("The file name must end with .nir, .cal or .chk.")
    df: pd.DataFrame = window.df
    types: list[ColumnType] = window.column_types
    spectra = window.model.spectra_range
    if spectra is None:
        raise ValueError("The table has no spectra. WinISI files need spectra.")
    n_rows = df.shape[0]
    if n_rows == 0:
        raise ValueError("The table has no rows.")
    if n_rows > 32767:
        raise ValueError("WinISI files hold at most 32767 samples.")
    start, stop = spectra
    npoints = stop - start
    if npoints > 16383:
        raise ValueError("WinISI files hold at most 16383 data points per spectrum.")
    warnings: list[str] = []
    header = dict(window.file_header)
    raw = _raw_parts(window, n_rows)
    if raw is None:
        # Foreign data: model from a constant instrument column (e.g. JCAMP "INSTRUMENT TYPE"),
        # File ID from the source file name.
        if not header.get("Instrument Model"):
            for name in df.columns:
                if str(name).strip().lower() in ("instrument type", "instrument model", "instrument"):
                    values = {str(v).strip() for v in df[name].tolist() if not _missing(v)}
                    if len(values) == 1:
                        header["Instrument Model"] = values.pop()
                        break
        if not header.get("Instrument Model"):
            header["Instrument Model"] = UNKNOWN_INSTRUMENT
        if FILE_ID not in header:
            header[FILE_ID] = Path(window.source.get("file", "")).name

    # ------------------------------------------------------- constituents
    group = CONSTITUENT_GROUP[filetype]
    constituents = [i for i, t in enumerate(types) if group is not None and t == group]
    numeric = [i for i in constituents if pd.api.types.is_numeric_dtype(df.dtypes.iloc[i])
               and not pd.api.types.is_bool_dtype(df.dtypes.iloc[i])]
    if len(numeric) < len(constituents):
        warnings.append(f"{len(constituents) - len(numeric)} non-numeric {group.label} "
                        "column(s) were left out.")
    if len(numeric) > MAX_CONSTITUENTS:
        warnings.append(f"Only the first {MAX_CONSTITUENTS} of {len(numeric)} constituents "
                        "were written (WinISI limit).")
        numeric = numeric[:MAX_CONSTITUENTS]
    if group is not None and not numeric:
        warnings.append(f"The table has no {group.label} columns: the file has no constituents.")
    nconst = len(numeric)
    names_block = bytearray(raw["header"][0x180:0x380]) if raw else bytearray(0x200)
    for k, i in enumerate(numeric):
        if _put_text(names_block, 16 * k, 16, str(df.columns[i])):
            warnings.append(f"Constituent name {df.columns[i]!r} was shortened to 15 characters.")
    const_values = df.iloc[:, numeric].to_numpy(dtype=float) if numeric else np.zeros((n_rows, 0))
    missing_const = int(np.isnan(const_values).sum())
    if missing_const:
        warnings.append(f"{missing_const} missing constituent value(s) were written as 0.")
    const_values = np.nan_to_num(const_values, nan=0.0)

    # ------------------------------------------------------------ spectra
    spec = df.iloc[:, start:stop].to_numpy(dtype=float)
    missing_spec = int(np.isnan(spec).sum())
    if missing_spec:
        warnings.append(f"{missing_spec} missing spectra value(s) were written as 0.")
    spec = np.nan_to_num(spec, nan=0.0).astype("<f4")
    axis = [str(n) for n in df.columns[start:stop]]

    inst = None
    if raw is not None:
        candidate = bytearray(raw["header"][0x80:0x180])
        if struct.unpack_from("<h", raw["header"], 6)[0] == npoints and \
                _axis_names(candidate, npoints) == [_format_wavelength(float(a)) for a in axis]:
            inst = candidate
    if inst is None:
        inst, exact = _instrument_block(header, axis)
        if not exact:
            warnings.append("The wavelengths were rounded to float32 precision; "
                            "check the spectra axis in WinISI.")
        try:
            if float(axis[-1]) < float(axis[0]):
                warnings.append("The spectra axis is descending (e.g. wavenumbers); "
                                "WinISI expects wavelengths in nm.")
        except ValueError:
            pass
    if SERIAL_NO in header:
        _put_text(inst, 0x17, 9, header[SERIAL_NO])

    # ------------------------------------------------------- main header
    main = bytearray(raw["header"][:0x80]) if raw else bytearray(0x80)
    ignored_col = next((i for i, t in enumerate(types)
                        if t == ColumnType.IGNORED and pd.api.types.is_bool_dtype(df.dtypes.iloc[i])), None)
    ignored = df.iloc[:, ignored_col].astype(bool).tolist() if ignored_col is not None else [False] * n_rows
    n_ignored = sum(ignored)
    struct.pack_into("<5h", main, 0, filetype, n_rows - n_ignored, n_ignored, npoints, nconst)
    if raw is None:
        file_date = _to_datetime(header.get("File Date")) or datetime.now()
        struct.pack_into("<H", main, 0x0A, _dos_date(file_date))
        struct.pack_into("<I", main, 0x0C, _time_t(file_date))
    for name in (FILE_ID, MASTER_NO):
        if name in header or raw is None:
            offset, size = HEADER_TEXT_FIELDS[name]
            if _put_text(main, offset, size, header.get(name, "")):
                warnings.append(f"{name} was shortened to {size - 1} characters.")
    basis = as_received if as_received is not None else stored_as_received(window)
    if basis is not None and bool(struct.unpack_from("<h", main, MOISTURE_FLAG)[0]) != basis:
        struct.pack_into("<h", main, MOISTURE_FLAG, 1 if basis else 0)

    # ---------------------------------------------------------- samples
    numbers = _column(df, "Sample Number")
    id_columns = [i for i, t in enumerate(types) if t == ColumnType.SAMPLE_ID]
    full_ids = None
    if numbers is None:
        numbers = df.iloc[:, id_columns[0]].tolist() if id_columns else list(range(1, n_rows + 1))
        if "Sample ID #1" not in df.columns:
            full_ids = numbers  # keep the full sample ID: the number field is short
    date_values = _column(df, "Date/Time")
    if date_values is None:
        dt_cols = [i for i, t in enumerate(types) if t == ColumnType.DATETIME]
        date_values = df.iloc[:, dt_cols[0]].tolist() if dt_cols else None
    products = _column(df, "Product Code")
    standard = _column(df, "Standardization")
    texts = {name: _column(df, name) for name in TEXT_FIELDS}
    if full_ids is not None:
        texts["Sample ID #1"] = full_ids
    now = datetime.now()
    shortened = 0
    bad_dates = 0

    spec_pad = _roundup128(npoints * 4) - npoints * 4
    tail_ok = raw is not None and len(raw["tail"]) == 16 * n_rows
    index = bytearray(raw["tail"]) if tail_ok else bytearray(16 * n_rows)
    records = []
    for r in range(n_rows):
        h = bytearray(raw["samples"][r]) if raw else bytearray(0x100)
        number = numbers[r]
        if isinstance(number, float) and number.is_integer():
            number = int(number)
        if _put_text(h, 0, NUMBER_SIZE, "" if _missing(number) else number):
            shortened += 1
        if raw is None:
            struct.pack_into("<h", h, 0x0D, (r + 1) if r < 32767 else 0)
        h[0x0F] = 1 if ignored[r] else 0
        if date_values is not None and raw is not None and str(date_values[r]) == _date_time_text(
                struct.unpack_from("<H", h, 0x10)[0], struct.unpack_from("<I", h, 0xD6)[0]):
            dt = None  # unchanged: keep the original bytes
        elif date_values is not None:
            dt = _to_datetime(date_values[r])
            if dt is None and not _missing(date_values[r]) and date_values[r] != "":
                bad_dates += 1
        else:
            dt = None
        if dt is None and raw is None:
            dt = now
        if dt is not None:
            struct.pack_into("<H", h, 0x10, _dos_date(dt))
            struct.pack_into("<I", h, 0xD6, _time_t(dt))
        if products is not None:
            try:
                code = int(products[r])
            except (TypeError, ValueError):
                code = 0
            if struct.unpack_from("<h", h, 0x12)[0] != code:
                struct.pack_into("<h", h, 0x12, max(-32768, min(32767, code)))
        for name, (offset, size) in TEXT_FIELDS.items():
            values = texts[name]
            if values is not None and _put_text(h, offset, size, values[r]):
                shortened += 1
        if standard is not None:
            yes = str(standard[r]).strip().upper() in ("YES", "1", "TRUE")
            if bool(struct.unpack_from("<h", h, 0xD4)[0]) != yes:
                struct.pack_into("<h", h, 0xD4, 1 if yes else 0)

        entry = 16 * r
        index[entry:entry + NUMBER_SIZE] = h[0:NUMBER_SIZE]
        if not tail_ok:
            index[entry + 0x0D:entry + 0x0F] = h[0x0D:0x0F]
        index[entry + 0x0F] = h[0x0F]

        const = np.zeros(MAX_CONSTITUENTS, dtype="<f4")
        const[:nconst] = const_values[r]
        records.append(bytes(h) + spec[r].tobytes() + bytes(spec_pad) + const.tobytes())

    if shortened:
        warnings.append(f"{shortened} text value(s) were too long for their WinISI field "
                        "and were shortened.")
    if bad_dates:
        warnings.append(f"{bad_dates} date/time value(s) could not be read; "
                        "the file has no date for those samples.")

    with open(path, "wb") as fh:
        fh.write(bytes(main))
        fh.write(bytes(inst))
        fh.write(bytes(names_block))
        for record in records:
            fh.write(record)
        fh.write(bytes(index))
    return warnings
