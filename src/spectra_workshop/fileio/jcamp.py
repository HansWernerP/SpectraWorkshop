"""Reader for JCAMP-DX spectra files (*.dx, *.jdx).

Supports single-spectrum files and LINK files with many spectrum blocks,
XYDATA in (X++(Y..Y)) form with plain numbers (AFFN) or compressed ASDF
(SQZ, DIF, DUP), and (XY..XY) pairs.

The result is a DataFrame with one row per spectrum, in the same layout as the
CSV import: "Sample ID", then one column per X value, then the metadata.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from spectra_workshop.core.column_types import REFERENCE_COLUMNS_ATTR, SOURCE_ATTR

MISSING_VALUE = -9.973e23  # Perten instruments write this for "no value"

# Labels that describe the data itself and do not become metadata columns.
_SKIP_LABELS = {
    "TITLE", "JCAMPDX", "DATATYPE", "BLOCKS", "BLOCKID", "END", "XYDATA", "XYPOINTS",
    "PEAKTABLE", "FIRSTX", "LASTX", "NPOINTS", "DELTAX", "XFACTOR", "YFACTOR",
    "FIRSTY", "MINX", "MAXX", "MINY", "MAXY", "DATE", "TIME", "LONGDATE",
    "CONCENTRATIONS", "PERTENSAMPLEINFO", "PERTENTYPES",
}

_NUMBER_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_X_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+))")
_ASDF_CHARS = set("@ABCDEFGHIabcdefghi%JKLMNOPQRjklmnopqrSTUVWXYZs")
_ASDF_TOKEN_RE = re.compile(r"[@A-Ia-i%J-Rj-rS-Zs]\d*|[+-]?(?:\d+\.?\d*|\.\d+)")
_SQZ = {"@": 0, **{c: i for i, c in enumerate("ABCDEFGHI", 1)}, **{c: -i for i, c in enumerate("abcdefghi", 1)}}
_DIF = {"%": 0, **{c: i for i, c in enumerate("JKLMNOPQR", 1)}, **{c: -i for i, c in enumerate("jklmnopqr", 1)}}
_DUP = {c: i for i, c in enumerate("STUVWXYZs", 1)}


def _norm(label: str) -> str:
    """JCAMP label comparison ignores case, spaces, '-', '/' and '_'."""
    return re.sub(r"[\s\-/_]", "", label).upper()


@dataclass
class _Block:
    labels: dict[str, tuple[str, str]] = field(default_factory=dict)  # norm -> (original, value)
    extra: dict[str, str] = field(default_factory=dict)  # "$$ key=value" comment entries
    data_lines: list[str] = field(default_factory=list)
    data_form: str = ""

    def get(self, norm_label: str, default: str = "") -> str:
        return self.labels.get(norm_label, ("", default))[1].strip()


# ---------------------------------------------------------------- file level
def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _parse_blocks(text: str) -> list[_Block]:
    """Split the file into blocks and collect their labels. Returns only blocks with data."""
    stack: list[_Block] = []
    done: list[_Block] = []
    current_label = None

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("##"):
            label, _, value = stripped[2:].partition("=")
            value = value.split("$$", 1)[0] if _norm(label) not in ("TITLE", "END") else value
            norm = _norm(label)
            if norm == "TITLE":
                stack.append(_Block())
            if not stack:
                continue
            block = stack[-1]
            if norm == "END":
                done.append(stack.pop())
                current_label = None
                continue
            block.labels[norm] = (label.strip(), value.strip())
            current_label = norm
            if norm in ("XYDATA", "XYPOINTS", "PEAKTABLE"):
                block.data_form = value.strip()
            continue

        if not stack or current_label is None:
            continue
        block = stack[-1]
        if current_label in ("XYDATA", "XYPOINTS", "PEAKTABLE"):
            data = line.split("$$", 1)[0]
            if data.strip():
                block.data_lines.append(data)
        elif stripped.startswith("$$"):
            key, sep, value = stripped[2:].partition("=")
            if sep:
                block.extra[key.strip()] = value.strip()
        else:
            original, value = block.labels[current_label]
            block.labels[current_label] = (original, value + "\n" + line)

    done.extend(stack)  # tolerate a missing ##END
    return [b for b in done if b.data_lines]


# --------------------------------------------------------------- data decode
def _decode_asdf(text: str) -> tuple[list[float], bool]:
    """Decode one compressed ASDF line. Returns (values, ended_in_dif_mode)."""
    values: list[float] = []
    last_token_was_dif = False
    last_diff = 0.0
    for token in _ASDF_TOKEN_RE.findall(text):
        head, digits = token[0], token[1:]
        if head in _SQZ:
            value = float(f"{abs(_SQZ[head])}{digits}") * (-1 if _SQZ[head] < 0 or head in "abcdefghi" else 1)
            values.append(value)
            last_token_was_dif = False
        elif head in _DIF:
            diff = float(f"{abs(_DIF[head])}{digits}") * (-1 if head in "jklmnopqr" else 1)
            values.append(values[-1] + diff)
            last_diff = diff
            last_token_was_dif = True
        elif head in _DUP:
            count = int(f"{_DUP[head]}{digits}")
            for _ in range(count - 1):
                values.append(values[-1] + last_diff if last_token_was_dif else values[-1])
        else:  # plain number inside a compressed line
            values.append(float(token))
            last_token_was_dif = False
    return values, last_token_was_dif


def _decode_xpp_y(lines: list[str]) -> list[float]:
    """Decode (X++(Y..Y)) data lines into a flat list of raw Y values."""
    ys: list[float] = []
    previous_ended_dif = False
    for line in lines:
        match = _X_RE.match(line)
        if not match:
            continue
        rest = line[match.end():]
        if any(c in _ASDF_CHARS for c in rest):
            values, ended_dif = _decode_asdf(rest)
            if previous_ended_dif and values:
                values = values[1:]  # Y check value: repeats the last Y of the previous line
            previous_ended_dif = ended_dif
        else:
            values = [float(v) for v in _NUMBER_RE.findall(rest)]
            previous_ended_dif = False
        ys.extend(values)
    return ys


def _block_spectrum(block: _Block) -> tuple[np.ndarray, np.ndarray]:
    """Return (x, y) of a data block in real units."""
    xfactor = float(block.get("XFACTOR", "1") or 1)
    yfactor = float(block.get("YFACTOR", "1") or 1)

    if "XY..XY" in block.data_form.replace(" ", "").upper():
        numbers = [float(v) for line in block.data_lines for v in _NUMBER_RE.findall(line)]
        pairs = np.array(numbers[: len(numbers) // 2 * 2]).reshape(-1, 2)
        return pairs[:, 0] * xfactor, pairs[:, 1] * yfactor

    ys = np.array(_decode_xpp_y(block.data_lines), dtype=float) * yfactor
    npoints = int(float(block.get("NPOINTS", "0") or 0)) or len(ys)
    first_x = float(block.get("FIRSTX"))
    last_x = float(block.get("LASTX"))
    x = np.linspace(first_x, last_x, npoints)
    # Some writers pad the last line with zeros: keep exactly NPOINTS values.
    if len(ys) >= npoints:
        ys = ys[:npoints]
    else:
        ys = np.concatenate([ys, np.full(npoints - len(ys), np.nan)])
    return x, ys


# ------------------------------------------------------------------ metadata
def _parse_tuples(value: str) -> list[list[str]]:
    """Parse lines like '(Asche(NIR), 1.23, <unknown>),' into lists of fields.

    Works line by line, so names may contain brackets themselves.
    """
    result = []
    for line in value.splitlines():
        line = line.strip().rstrip(",").strip()
        if line.startswith("(") and line.endswith(")"):
            result.append([f.strip() for f in line[1:-1].split(",")])
    return result


def _block_datetime(block: _Block) -> str:
    long_date = block.get("LONGDATE")
    if long_date:
        return long_date
    date, time = block.get("DATE"), block.get("TIME")
    if not date:
        return time
    parsed = None
    if re.fullmatch(r"\d{2}/\d{2}/\d{2}", date):  # JCAMP-DX 4.24: YY/MM/DD
        parsed = datetime.strptime(date, "%y/%m/%d")
    elif re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", date):
        parsed = datetime.strptime(date, "%d.%m.%Y")
    date_text = parsed.strftime("%Y-%m-%d") if parsed else date
    return f"{date_text} {time}".strip()


def _concentration_names(block: _Block) -> list[str]:
    names = []
    for fields in _parse_tuples(block.get("CONCENTRATIONS")):
        if len(fields) >= 2:
            names.append(",".join(fields[:-2]) if len(fields) >= 3 else fields[0])
    return names


def _block_metadata(block: _Block) -> dict[str, object]:
    meta: dict[str, object] = {}
    date_time = _block_datetime(block)
    if date_time:
        meta["Date/Time"] = date_time

    for norm, (original, value) in block.labels.items():
        if norm in _SKIP_LABELS:
            continue
        first_line = value.split("\n", 1)[0].strip()
        if first_line:
            meta[original] = first_line
    for key, value in block.extra.items():
        meta[key] = value

    for fields in _parse_tuples(block.get("CONCENTRATIONS")):
        if len(fields) < 2:
            continue
        # (name, value, unit): the name itself may contain commas
        name, value = (",".join(fields[:-2]), fields[-2]) if len(fields) >= 3 else fields
        try:
            number = float(value)
            meta[name] = np.nan if number <= MISSING_VALUE / 10 else number
        except ValueError:
            meta[name] = value or np.nan
    for norm in ("PERTENTYPES", "PERTENSAMPLEINFO"):
        for fields in _parse_tuples(block.get(norm)):
            if len(fields) >= 2 and fields[0]:
                meta[fields[0]] = ",".join(fields[1:]).strip()
    return meta


def _format_x(x: float) -> str:
    if float(x).is_integer():
        return str(int(x))
    return f"{x:.6f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- public API
def read_jcamp_file(path: Path) -> list[pd.DataFrame]:
    """Read a JCAMP-DX file.

    Returns one DataFrame per distinct X axis (normally exactly one). Each row is
    one spectrum.
    """
    blocks = _parse_blocks(_read_text(path))
    if not blocks:
        raise ValueError("The file contains no spectrum data (##XYDATA).")

    groups: dict[tuple[str, ...], list[dict[str, object]]] = {}
    concentrations: set[str] = set()
    for number, block in enumerate(blocks, start=1):
        concentrations.update(_concentration_names(block))
        x, y = _block_spectrum(block)
        x_names = tuple(_format_x(v) for v in x)
        sample_id = block.get("TITLE") or block.get("SAMPLEDESCRIPTION") or f"Spectrum {number}"
        row: dict[str, object] = {"Sample ID": sample_id}
        row.update(zip(x_names, y))
        row.update({k: v for k, v in _block_metadata(block).items() if k not in row})
        groups.setdefault(x_names, []).append(row)

    frames = []
    for x_names, rows in groups.items():
        df = pd.DataFrame(rows)
        # Keep: Sample ID, spectrum (in file order), metadata (in order of appearance).
        meta_cols = [c for c in df.columns if c != "Sample ID" and c not in set(x_names)]
        df = df[["Sample ID", *x_names, *meta_cols]].copy()
        # Tell the column classification which columns come from ##CONCENTRATIONS.
        df.attrs[REFERENCE_COLUMNS_ATTR] = [c for c in meta_cols if c in concentrations]
        df.attrs[SOURCE_ATTR] = {"file": Path(path).name, "format": "JCAMP-DX"}
        frames.append(df)
    return frames
