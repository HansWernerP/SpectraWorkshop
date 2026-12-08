"""Reader for WinISI equation files (*.eqa).

Layout as read by MONITOR.EXE / written by GLOBAL.EXE (see WinISI1.5e/monitor_py/mcore.py
and WinISI1.5e/global_py/RE_NOTES.md), little endian:
    0x000  128 bytes  main header: 0x00 type (8 MLR, 9 PCR/PLS/MPLS), 0x02 number of
                      equations, 0x04 deleted, 0x06 number of data points
    0x080  256 bytes  instrument block (wavelength description, as in the spectra files)
    0x180  equations, each a 128 byte header followed by its body:
        header: 0x00 name(16) 0x12 coefficients 0x14 N 0x16 original B0 0x1a B0 0x1e mean
                0x22 SEC 0x26 RSQ 0x2a SECV 0x2e 1-VR 0x32 H factor 0x38 type (0 MLR, 1 PLS)
                0x3a scatter 0x3c method 0x3e CV groups 0x42 terms 0x44 passes
                0x46 critical T 0x4a critical H 0x4e critical F (floats except the words)
        body:   scatter 4-6: mean spectrum (np floats), scatter 5: weights (np floats)
                PLS: math (4 words) use flags (np bytes) coefficients (terms floats)
                MLR: per term 0x18 bytes (coef f, F f, point h, -1 h, math 4 h, x mean f)
                     followed by row k of the triangular matrix (k+1 floats); padded to 128.

The import gives one table: one row per equation, the regression coefficients as spectrum
(at the wavelengths of the used data points, empty elsewhere) and the calibration
statistics as further columns.
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pandas as pd

from spectra_workshop.core.column_types import FILE_HEADER_ATTR, SOURCE_ATTR
from spectra_workshop.fileio.winisi import _clean32, _cstr, _file_header, _format_wavelength, _Instrument

EQA_TYPES = (8, 9)
HEADER_SIZE = 0x180
EQ_HEADER_SIZE = 0x80

METHOD_NAMES = {0: "Step-up", 1: "Stepwise", 2: "PCR", 3: "PLS", 4: "Modified PLS"}
SCATTER_NAMES = {0: "None", 1: "SNV and Detrend", 2: "SNV only", 3: "Detrend only",
                 4: "Standard MSC", 5: "Weighted MSC", 6: "Inverse MSC"}


def _roundup128(n: int) -> int:
    return (n + 127) & ~127


def _lost_points(math: tuple[int, int, int, int]) -> int:
    """Data points lost by the math treatment (derivative, gap, smooth, smooth2)."""
    d, g, s, s2 = math
    return max(0, d) * max(0, g) + max(0, s - 1) + max(0, s2 - 1)


def _math_text(math: tuple[int, int, int, int]) -> str:
    return ",".join(str(v) for v in math)


def _read_equation(data: bytes, off: int, npoints: int) -> tuple[dict, dict[int, float], int]:
    """One equation at off -> (statistics row, {data point index: coefficient}, end offset)."""
    h = data[off:off + EQ_HEADER_SIZE]
    if len(h) < EQ_HEADER_SIZE:
        raise ValueError("The equation file is truncated.")

    def w(o: int) -> int:
        return struct.unpack_from("<h", h, o)[0]

    def f(o: int) -> float:
        return _clean32(struct.unpack_from("<f", h, o)[0])

    ncoef, eq_type, scatter, method = w(0x12), w(0x38), w(0x3A), w(0x3C)
    p = off + EQ_HEADER_SIZE
    if scatter in (4, 5, 6):  # mean spectrum (and weights) of the MSC
        p += 4 * npoints * (2 if scatter == 5 else 1)

    coefficients: dict[int, float] = {}
    if eq_type == 1:  # PCR / PLS / MPLS: one coefficient per used data point
        math = struct.unpack_from("<4h", data, p)
        p += 8
        flags = data[p:p + npoints]
        p += npoints
        coefs = struct.unpack_from(f"<{ncoef}f", data, p)
        p += 4 * ncoef
        # Flag index = data point of the treated spectrum; the treated data are aligned with
        # the raw data points by half the points lost by the math treatment.
        shift = _lost_points(math) // 2
        used = [i for i, flag in enumerate(flags) if flag]
        for index, coef in zip(used, coefs):
            coefficients[index + shift] = _clean32(coef)
        terms = w(0x42)
        math_text = _math_text(math)
        end = p
    elif eq_type == 0:  # MLR: one data point (with its own math treatment) per term
        maths = []
        for k in range(ncoef):
            coef, _f_value, point, _, d, g, s, s2, _mean = struct.unpack_from("<ffhh4hf", data, p)
            coefficients[point] = _clean32(coef)
            maths.append(_math_text((d, g, s, s2)))
            p += 0x18 + 4 * (k + 1)
        terms = ncoef
        math_text = "; ".join(dict.fromkeys(maths))
        end = off + EQ_HEADER_SIZE + _roundup128(p - off - EQ_HEADER_SIZE)
    else:
        raise ValueError(f"Unknown equation type {eq_type} in equation '{_cstr(h[:16])}'.")

    row = {
        "Constituent": _cstr(h[:16]),
        "Method": METHOD_NAMES.get(method, "MLR" if eq_type == 0 else str(method)),
        "Math Treatment": math_text,
        "Scatter Correction": SCATTER_NAMES.get(scatter, str(scatter)),
        "Terms": terms,
        "N": w(0x14),
        "Mean": f(0x1E),
        "SEC": f(0x22),
        "RSQ": f(0x26),
        "SECV": f(0x2A),
        "1-VR": f(0x2E),
        "B0": f(0x1A),
        "CV Groups": w(0x3E),
        "Passes": w(0x44),
        "Critical T": f(0x46),
        "Critical H": f(0x4A),
        "Critical F": f(0x4E),
    }
    return row, coefficients, end


def read_eqa_file(path: Path) -> list[pd.DataFrame]:
    """Read a WinISI equation file into a DataFrame (one row per equation)."""
    data = Path(path).read_bytes()
    if len(data) < HEADER_SIZE:
        raise ValueError("The file is too short to be a WinISI equation file.")
    filetype, nequations, ndeleted, npoints = struct.unpack_from("<4h", data, 0)
    if filetype not in EQA_TYPES:
        raise ValueError(f"This is not a WinISI equation file (file type {filetype}).")
    if npoints <= 0:
        raise ValueError("The equation file contains no spectral data points.")

    inst = _Instrument(data[0x80:0x180])
    rows: list[dict] = []
    coefficients = []
    off = HEADER_SIZE
    for _ in range(max(0, nequations + ndeleted)):
        if off + EQ_HEADER_SIZE > len(data):
            break
        row, coefs, off = _read_equation(data, off, npoints)
        rows.append(row)
        coefficients.append(coefs)
    if not rows:
        raise ValueError("The equation file contains no equations.")

    names: list[str] = []
    for i, row in enumerate(rows):
        name = row["Constituent"] or f"#{i + 1}"
        while name in names:
            name += "_"
        names.append(name)
        row["Constituent"] = name

    wavelengths = [_format_wavelength(inst.wavelength(i)) for i in range(npoints)]
    spectra = np.full((len(rows), npoints), np.nan)
    for r, coefs in enumerate(coefficients):
        for index, coef in coefs.items():
            if 0 <= index < npoints:
                spectra[r, index] = coef

    meta = pd.DataFrame(rows)
    # Layout like the spectra imports: ID column, coefficient spectrum, statistics.
    df = pd.concat([meta[["Constituent"]], pd.DataFrame(spectra, columns=wavelengths),
                    meta.drop(columns=["Constituent"])], axis=1)
    header = _file_header(data, inst)
    header["File Type"] = "Equation File (MLR)" if filetype == 8 else "Equation File"
    df.attrs[FILE_HEADER_ATTR] = header
    df.attrs[SOURCE_ATTR] = {"file": Path(path).name, "format": "WinISI Equation"}
    return [df]
