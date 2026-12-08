"""Reader for WinISI spectra files (*.nir, *.cal, *.chk, *.red) and predicted value
files (*.anl).

Based on the WinISI 1.50e ports in WinISI1.5e/fileconv_py/isi.py (file layout,
wavelength calculation) and WinISI1.5e/fileview_py/fvcore.py (sample header
fields, sample count). Kept self-contained so the viewer runs without that folder.

File layout (little endian):
    0x000  128 bytes  main header
    0x080  256 bytes  instrument block (wavelength description)
    0x180  512 bytes  constituent names (32 x 16 bytes)
    0x380  records    one per sample:
              256 bytes              sample header
              npoints x float32      spectrum, padded to a multiple of 128 bytes
              128 bytes              constituent values (32 x float32)
"""

from __future__ import annotations

import math
import struct
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from spectra_workshop.core.column_types import (
    ESTIMATE_COLUMNS_ATTR,
    FILE_HEADER_ATTR,
    IGNORED_COLUMNS_ATTR,
    SOURCE_ATTR,
    WINISI_RAW_ATTR,
    MD_VALUE_COLUMNS_ATTR,
    REFERENCE_COLUMNS_ATTR,
)

HEADER_SIZE = 0x380

INSTRUMENT_NAMES = [  # index = instrument type word at 0x80 (from isi.py)
    "PSCO 4250A", "PSCO 51A", "PSCO 4250B", "PSCO 6250", "PSCO 6250V", "PSCO 6250P",
    "PSCO 6250PV", "Technicon 500", "Technicon 400", "NIRSystems 6500", "NIRSystems 5500",
    "NIRSystems 5000", "NIRSystems 4500", "Infratec", "Guided Wave"]

# Editable text fields of the header: name -> (offset, size). Offsets of the instrument
# block are relative to the file start (block at 0x80).
FILE_ID = "File ID"
MASTER_NO = "Master No."
SERIAL_NO = "Serial No."
# Header fields not shown in Properties, kept so a WinISI file can be written again.
INSTRUMENT_TYPE = "Instrument Type"   # instrument type word (index into INSTRUMENT_NAMES)
# Moisture basis of the lab values (main header word 0x62), shown and editable in Properties.
MOISTURE_BASIS = "Moisture Basis"
AS_RECEIVED = "As Received"
DRY_MATTER = "Dry Matter"
MOISTURE_BASES = (DRY_MATTER, AS_RECEIVED)
LEGACY_AS_RECEIVED = "As Received Basis"  # "YES"/"NO", written by an earlier version
UNKNOWN_INSTRUMENT = "unknown"
HEADER_TEXT_FIELDS = {FILE_ID: (0x12, 0x47), MASTER_NO: (0x59, 9), SERIAL_NO: (0x80 + 0x17, 9)}

FILE_TYPES = {
    1: "Spectra File", 2: "Spectra and Constituent Data File",
    3: "Spectra and Predicted Values", 17: "Library File", 19: "Converted Decomp File",
    20: "Library File", 23: "Library II File", 36: "Reduced File", 38: "Diagnostics File",
}
SPECTRA_TYPES = set(FILE_TYPES)  # all types FileView shows as sample lists
PREDICTED_TYPES = {3}            # constituent values are predictions, not lab values
PREDICTED_VALUE_TYPE = 4         # *.anl: predicted values only, no spectra


def _cstr(raw: bytes) -> str:
    """Bytes up to the first NUL, decoded with the ANSI code page WinISI used."""
    end = raw.find(b"\0")
    return (raw[:end] if end >= 0 else raw).decode("cp1252", errors="replace").strip()


def _clean32(x: float) -> float:
    """float32 value as the float64 of its shortest decimal text (0.06666666, not
    0.06666666269302368): same float32, but exact in Excel and text exports."""
    return float(str(np.float32(x)))


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _roundup128(n: int) -> int:
    return (((n - 1) & 0xFFFF) | 0x7F) + 1 & 0xFFFF


# --------------------------------------------------------------- wavelengths
class _Instrument:
    """256 byte instrument block at file offset 0x80."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def _w(self, o: int) -> int:
        return struct.unpack_from("<h", self.raw, o)[0]

    def _f(self, o: int) -> float:
        return struct.unpack_from("<f", self.raw, o)[0]

    @property
    def instrument(self) -> int: return self._w(0)
    @property
    def nseg(self) -> int: return self._w(0x20)
    @property
    def wavetype(self) -> int: return self._w(0x4A)
    @property
    def eoc_per_rev(self) -> int: return self._w(0xA0)

    def pts(self, i: int) -> int: return self._w(0x22 + 2 * i)
    def start(self, i: int) -> float: return self._f(0x4C + 4 * i)
    def inc(self, i: int) -> float: return self._f(0x68 + 4 * i)
    def end(self, i: int) -> float: return self._f(0x84 + 4 * i)

    def _seg_wavelength(self, seg: int, idx: int) -> float:
        wt = self.wavetype
        if wt == 0:  # tilting filter
            a = (self.end(seg) + (self.pts(seg) - 1 - idx)) * 2.0 * math.pi / self.eoc_per_rev
            r = math.sin(a) / self.inc(seg) if abs(a) <= 1.0 else 2.0
            return _f32(math.sqrt(1.0 - r * r) * self.start(seg)) if abs(r) <= 1.0 else float("nan")
        if wt == 1:  # equal spacing
            return _f32(self.start(seg) + _f32(self.inc(seg) * idx))
        if wt == 2:  # fixed filter
            return self.start(seg)
        if wt == 3:  # sine spacing
            return _f32(math.sin(self.inc(seg) + (idx + 1) * _f32(0.0004363319603726268)) * self.start(seg))
        return float("nan")

    def segment_texts(self) -> list[str]:
        """One line per wavelength segment, e.g. "400-2498, 2 (1050 points)"."""
        lines = []
        for i in range(max(0, min(self.nseg, 7))):
            if self.wavetype == 1:
                text = (f"{_format_wavelength(self.start(i))}-{_format_wavelength(self.end(i))}, "
                        f"{_format_wavelength(self.inc(i))}")
            else:
                text = _format_wavelength(self.start(i))
            lines.append(f"{text} ({self.pts(i)} points)")
        return lines

    def wavelength(self, idx: int) -> float:
        if self.instrument == 8:  # Technicon 400 filter instrument: filter numbers
            return float(idx + 1)
        seg, i = 0, idx
        while not (self.pts(seg) > i) and self.nseg - 1 > seg:
            i -= self.pts(seg)
            seg += 1
        return self._seg_wavelength(seg, i)


# ------------------------------------------------------------- sample fields
def _dos_date(d: int) -> datetime | None:
    if not d:
        return None
    try:
        return datetime((d >> 9) + 1980, (d >> 5) & 0x0F, d & 0x1F)
    except ValueError:
        return None


def _local_time(t: int) -> datetime | None:
    """time_t of the sample header: UTC seconds, shown in local time (as WinISI 4.x)."""
    if t <= 0 or t > 0x7FFFFFFF:
        return None
    try:
        return datetime.fromtimestamp(t)
    except (OverflowError, OSError, ValueError):
        return None


def _date_time_text(dos_date: int, time_t: int) -> str:
    """Date from the DOS date field, time of day from the time_t field (like FileView)."""
    date = _dos_date(dos_date)
    clock = _local_time(time_t)
    text = date.strftime("%Y-%m-%d") if date else ""
    if clock:
        text = f"{text} {clock.strftime('%H:%M:%S')}".strip()
    return text


def _format_wavelength(x: float) -> str:
    return "%g" % x


def _header_text(data: bytes, name: str) -> str:
    offset, size = HEADER_TEXT_FIELDS[name]
    return _cstr(data[offset:offset + size])


def _file_header(data: bytes, inst: "_Instrument | None") -> dict[str, object]:
    """Header fields shown in the Properties panel (as FileView's header_info)."""
    info: dict[str, object] = {
        "File Date": _date_time_text(struct.unpack_from("<H", data, 0x0A)[0],
                                     struct.unpack_from("<I", data, 0x0C)[0]),
        FILE_ID: _header_text(data, FILE_ID),
        MASTER_NO: _header_text(data, MASTER_NO),
    }
    if inst is not None:  # spectra files only; .anl files have no instrument block
        model = _cstr(inst.raw[2:0x17])
        if not model:
            known = 0 <= inst.instrument < len(INSTRUMENT_NAMES)
            model = INSTRUMENT_NAMES[inst.instrument] if known else UNKNOWN_INSTRUMENT
        info[SERIAL_NO] = _header_text(data, SERIAL_NO)
        info["Instrument Model"] = model
        info["Segments"] = inst.segment_texts()
        info[INSTRUMENT_TYPE] = inst.instrument
        info[MOISTURE_BASIS] = AS_RECEIVED if struct.unpack_from("<h", data, 0x62)[0] else DRY_MATTER
    return info


# ------------------------------------------------------------------ public API
def read_winisi_file(path: Path) -> list[pd.DataFrame]:
    """Read a WinISI spectra or predicted value file into a DataFrame (one row per sample)."""
    data = Path(path).read_bytes()
    if len(data) >= 2 and struct.unpack_from("<h", data, 0)[0] == PREDICTED_VALUE_TYPE:
        df = _read_predicted_values(data)
        df.attrs[FILE_HEADER_ATTR] = _file_header(data, None)
        df.attrs[SOURCE_ATTR] = {"file": Path(path).name, "format": "WinISI"}
        return [df]
    if len(data) < HEADER_SIZE:
        raise ValueError("The file is too short to be a WinISI file.")

    filetype, nsamples, ndeleted, npoints, nconst = struct.unpack_from("<5h", data, 0)
    if filetype not in SPECTRA_TYPES:
        raise ValueError(f"This WinISI file type cannot be imported (type {filetype}). "
                         "Supported are spectra files (.nir, .cal, .chk, .red) and "
                         "predicted value files (.anl).")
    if npoints <= 0:
        raise ValueError("The file contains no spectral data points.")

    inst = _Instrument(data[0x80:0x180])
    nconst = max(0, min(nconst, 32))
    names_raw = data[0x180:0x380]
    const_names = []
    for i in range(nconst):
        name = _cstr(names_raw[16 * i:16 * i + 16]) or f"#{i + 1}"
        while name in const_names:
            name += "_"
        const_names.append(name)

    spec_size = _roundup128(npoints * 4)
    record_size = 0x100 + spec_size + 0x80
    available = max(0, (len(data) - HEADER_SIZE) // record_size)
    total = nsamples + ndeleted
    if total <= 0 or total > available:
        total = available  # newer WinISI versions append an index after the records

    wavelengths = [_format_wavelength(inst.wavelength(i)) for i in range(npoints)]

    spectra = np.empty((total, npoints), dtype=float)
    meta_rows = []
    sample_headers: list[str] = []
    for k in range(total):
        off = HEADER_SIZE + k * record_size
        h = data[off:off + 0x100]
        sample_headers.append(h.hex())
        spectra[k] = np.frombuffer(data, dtype="<f4", count=npoints, offset=off + 0x100)
        consts = struct.unpack_from("<32f", data, off + 0x100 + spec_size)

        row: dict[str, object] = {
            # 0x0D (word): unknown value ("position" in fvcore.py), not read for now.
            "Sample Number": _cstr(h[0:0x0D]),
            "Ignored": bool(h[0x0F]),  # WinISI "deleted": kept, but not used
            "Date/Time": _date_time_text(struct.unpack_from("<H", h, 0x10)[0],
                                         struct.unpack_from("<I", h, 0xD6)[0]),
            "Product Code": struct.unpack_from("<h", h, 0x12)[0],
            "Client Code": _cstr(h[0x14:0x1D]),
            "Operator": _cstr(h[0xB4:0xD4]),
            "Standardization": "YES" if struct.unpack_from("<h", h, 0xD4)[0] else "NO",
            "Sample ID #1": _cstr(h[0x1D:0x4F]),
            "Sample ID #2": _cstr(h[0x4F:0x81]),
            "Sample ID #3": _cstr(h[0x81:0xB3]),
        }
        for name, value in zip(const_names, consts[:nconst]):
            row[name] = _clean32(value)
        meta_rows.append(row)

    meta = pd.DataFrame(meta_rows)
    spec_df = pd.DataFrame(spectra, columns=wavelengths)
    # Layout like the other imports: Sample ID, spectrum, metadata.
    # Layout: Sample ID, Ignored flag, spectrum, other sample data, constituents.
    first = ["Sample Number", "Ignored"]
    df = pd.concat([meta[first], spec_df, meta.drop(columns=first)], axis=1)

    attr = ESTIMATE_COLUMNS_ATTR if filetype in PREDICTED_TYPES else REFERENCE_COLUMNS_ATTR
    df.attrs[attr] = list(const_names)
    df.attrs[FILE_HEADER_ATTR] = _file_header(data, inst)
    df.attrs[IGNORED_COLUMNS_ATTR] = ["Ignored"]
    df.attrs[SOURCE_ATTR] = {"file": Path(path).name, "format": "WinISI"}
    end = HEADER_SIZE + total * record_size
    df.attrs[WINISI_RAW_ATTR] = {
        "header": data[:HEADER_SIZE].hex(),
        "samples": sample_headers,                 # 256 byte sample headers
        "tail": data[end:].hex(),                  # data after the records (index), if any
    }
    return [df]


# ------------------------------------------------------- predicted value files
ANL_HEADER_SIZE = 0x80
ANL_CONST_SIZE = 0x18  # name(16), predicted value (float32), Global H of the equation (float32)


def _read_predicted_values(data: bytes) -> pd.DataFrame:
    """Predicted value file (type 4, *.anl), layout as fvtypes.PredictedFile.

    No instrument block and no spectra; records start at 0x80:
        0x00 sample number(13)  0x20 product code  0x22 client code(9)
        0x2B/0x5D/0x8F sample IDs (50 each)  0xC2 operator(32)
        0xE2 number of constituents  0xE4 date (DOS)  0xE6 time (time_t)
        0xEA Global H  0xEE Neighborhood H  (float32)
        0x100 constituents, 0x18 bytes each
    """
    if len(data) < ANL_HEADER_SIZE:
        raise ValueError("The file is too short to be a WinISI file.")
    nsamples, ndeleted = struct.unpack_from("<2h", data, 2)
    nconst = max(0, struct.unpack_from("<h", data, 8)[0])
    body = len(data) - ANL_HEADER_SIZE

    n = nsamples + ndeleted
    size = 0x100 + _roundup128(max(1, nconst) * ANL_CONST_SIZE)
    if n > 0 and body % n == 0 and body // n >= 0x100:
        size = body // n  # record size taken from the file when it divides evenly
    n = min(n, body // size) if n > 0 else body // size
    if n <= 0:
        raise ValueError("The file contains no samples.")

    rows = []
    record_headers: list[str] = []
    const_names: list[str] = []
    gh_names: dict[str, str] = {}
    for k in range(n):
        r = data[ANL_HEADER_SIZE + k * size:ANL_HEADER_SIZE + (k + 1) * size]
        record_headers.append(r[:0x100].hex())
        count = struct.unpack_from("<h", r, 0xE2)[0]
        global_h, neighborhood_h = struct.unpack_from("<2f", r, 0xEA)
        row: dict[str, object] = {
            "Sample Number": _cstr(r[0:0x0D]),
            "Date/Time": _date_time_text(struct.unpack_from("<H", r, 0xE4)[0],
                                         struct.unpack_from("<I", r, 0xE6)[0]),
            "Product Code": struct.unpack_from("<h", r, 0x20)[0],
            "Client Code": _cstr(r[0x22:0x2B]),
            "Operator": _cstr(r[0xC2:0xE2]),
            "Sample ID #1": _cstr(r[0x2B:0x5D]),
            "Sample ID #2": _cstr(r[0x5D:0x8F]),
            "Sample ID #3": _cstr(r[0x8F:0xC1]),
            "Constituents": count,
            "Global H": _clean32(global_h),
            "Neighborhood H": _clean32(neighborhood_h),
        }
        for j in range(max(0, min(count, (size - 0x100) // ANL_CONST_SIZE))):
            o = 0x100 + ANL_CONST_SIZE * j
            name = _cstr(r[o:o + 16]) or f"#{j + 1}"
            value, gh = struct.unpack_from("<2f", r, o + 16)
            if name not in const_names:
                const_names.append(name)
                gh_names[name] = f"{name} GH"
            row[name] = _clean32(value)
            row[gh_names[name]] = _clean32(gh)
        rows.append(row)

    columns = list(rows[0].keys())[:11] + const_names + [gh_names[c] for c in const_names]
    df = pd.DataFrame(rows).reindex(columns=columns)
    df.attrs[ESTIMATE_COLUMNS_ATTR] = list(const_names)
    df.attrs[MD_VALUE_COLUMNS_ATTR] = ["Global H", "Neighborhood H"] + [gh_names[c] for c in const_names]
    df.attrs[WINISI_RAW_ATTR] = {
        "header": data[:ANL_HEADER_SIZE].hex(),
        "samples": record_headers,                 # 256 byte record headers
        "tail": data[ANL_HEADER_SIZE + n * size:].hex(),
    }
    return df
