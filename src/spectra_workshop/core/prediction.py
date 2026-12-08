"""Prediction with WinISI equation files (*.eqa), as the WinISI program MONITOR does.

For every equation of the file and every sample of a data set:
    predicted value  B0 + sum coef * x of the pretreated spectrum (MONITOR 3:5436 PLS, 3:4f4c MLR)
    Global H (GH)    Mahalanobis distance to the centre of the calibration set, from the PCA file
                     with the same name as the equation file (*.pca, MONITOR 3:469a);
                     for MLR equations from the triangular matrix of the equation (3:53d4)
    Neighbourhood H  distance to the closest calibration sample in the score file with the same
    (NH)             name (*.lib, scores L*x of every calibration sample), with the scaling of the
                     PCA file (SCORES 3:15f0); MONITOR 1.50e itself took NH only from LB1/PL1 files.

Pretreatment as MONITOR 3:5b70: per instrument segment scatter correction (3:629a) and math
treatment (3:43c2: derivative x[i]-x[i+gap], smooth, second smooth; the result keeps the
index of the raw data points shifted by half the lost points). Computed in float64; WinISI
accumulates in float32, so the results differ from WinISI in the 5th to 6th digit.

File layouts: see eqa.py (equations) and WinISI1.5e/monitor_py/mcore.py, scores_py/score_core.py.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from spectra_workshop.fileio.winisi import _cstr, _Instrument

EQA_HEADER = 0x180
EQ_HEADER = 0x80


def _roundup128(n: int) -> int:
    return (n + 127) & ~127


# ======================================================================= files
@dataclass
class Equation:
    name: str
    type: int                        # 0 MLR, 1 PLS / PCR / MPLS
    n: int
    b0: float
    sec: float
    scatter: int
    mean: np.ndarray | None = None   # MSC reference spectrum (scatter 4-6)
    weights: np.ndarray | None = None  # weighted MSC (scatter 5)
    math: tuple[int, int, int, int] = (0, 0, 1, 1)
    flags: np.ndarray | None = None  # PLS: used points of the treated spectrum
    coef: np.ndarray | None = None
    terms: list[dict] = field(default_factory=list)  # MLR


@dataclass
class EquationFile:
    path: Path
    npoints: int
    segments: list[int]              # data points per instrument segment
    wavelengths: np.ndarray
    equations: list[Equation]


def read_equations(path: Path) -> EquationFile:
    data = Path(path).read_bytes()
    if len(data) < EQA_HEADER:
        raise ValueError("The file is too short to be a WinISI equation file.")
    filetype, neq, ndel, npoints = struct.unpack_from("<4h", data, 0)
    if filetype not in (8, 9):
        raise ValueError(f"This is not a WinISI equation file (file type {filetype}).")
    inst = _Instrument(data[0x80:0x180])
    equations = []
    p = EQA_HEADER
    for _ in range(max(0, neq + ndel)):
        if p + EQ_HEADER > len(data):
            break
        eq, p = _read_equation(data, p, npoints)
        equations.append(eq)
    if not equations:
        raise ValueError("The equation file contains no equations.")
    return EquationFile(Path(path), npoints, _segments(inst, npoints),
                        np.array([inst.wavelength(i) for i in range(npoints)]), equations)


def _segments(inst: _Instrument, npoints: int) -> list[int]:
    segs = [inst.pts(k) for k in range(max(1, min(inst.nseg, 7)))]
    if sum(segs) != npoints or any(s <= 0 for s in segs):
        segs = [npoints]
    return segs


def _read_equation(data: bytes, off: int, np_: int) -> tuple[Equation, int]:
    h = data[off:off + EQ_HEADER]
    w = lambda o: struct.unpack_from("<h", h, o)[0]  # noqa: E731
    f = lambda o: struct.unpack_from("<f", h, o)[0]  # noqa: E731
    eq = Equation(name=_cstr(h[:16]), type=w(0x38), n=w(0x14), b0=f(0x1A), sec=f(0x22), scatter=w(0x3A))
    nterms = w(0x12)
    p = off + EQ_HEADER
    if eq.scatter in (4, 5, 6):
        eq.mean = np.frombuffer(data, "<f4", np_, p).astype(float)
        p += 4 * np_
        if eq.scatter == 5:
            eq.weights = np.frombuffer(data, "<f4", np_, p).astype(float)
            p += 4 * np_
    if eq.type == 1:
        eq.math = struct.unpack_from("<4h", data, p)
        p += 8
        eq.flags = np.frombuffer(data, np.uint8, np_, p).astype(bool)
        p += np_
        eq.coef = np.frombuffer(data, "<f4", nterms, p).astype(float)
        return eq, p + 4 * nterms
    if eq.type == 0:
        q = p
        for k in range(nterms):
            coef, _f, point, _, d, g, s, s2, xmean = struct.unpack_from("<ffhh4hf", data, q)
            row = np.frombuffer(data, "<f4", k + 1, q + 0x18).astype(float)
            eq.terms.append({"coef": coef, "point": point, "math": (d, g, s, s2), "mean": xmean, "C": row})
            q += 0x18 + 4 * (k + 1)
        return eq, p + _roundup128(q - p)
    raise ValueError(f"Unknown equation type {eq.type} in equation '{eq.name}'.")


@dataclass
class PcaFile:
    """Loadings of the calibration set (*.pca, type 12)."""
    math: tuple[int, int, int, int]
    scatter: int
    mean: np.ndarray | None
    weights: np.ndarray | None
    flags: np.ndarray
    k: int                           # components used for H
    nsamp: int
    score_mean: np.ndarray           # k
    score_inv: np.ndarray            # k: 1 / eigenvalue
    loadings: np.ndarray             # ncomp x nx

    @property
    def factor(self) -> float:
        return self.nsamp / self.k


def read_pca(path: Path) -> PcaFile:
    d = Path(path).read_bytes()
    if len(d) < 0x190 or struct.unpack_from("<h", d, 0)[0] != 12:
        raise ValueError(f"Not a WinISI PCA file: {Path(path).name}")
    ncomp, scatter = struct.unpack_from("<h", d, 2)[0], struct.unpack_from("<h", d, 0x64)[0]
    dd, g, s, s2, np_, nx, k, nsamp = struct.unpack_from("<8h", d, 0x180)
    p = 0x190
    mean = weights = None
    if scatter in (4, 5, 6):
        mean = np.frombuffer(d, "<f4", np_, p).astype(float)
        p += 4 * np_
        if scatter == 5:
            weights = np.frombuffer(d, "<f4", np_, p).astype(float)
            p += 4 * np_
    flags = np.frombuffer(d, np.uint8, np_, p).astype(bool)
    p += np_
    smean = np.frombuffer(d, "<f4", k, p).astype(float)
    inv = np.frombuffer(d, "<f4", k, p + 4 * k).astype(float)
    p += 8 * k
    loadings = np.frombuffer(d, "<f4", ncomp * nx, p).astype(float).reshape(ncomp, nx)
    if ncomp <= 0 or k <= 0 or k > ncomp:
        raise ValueError(f"The PCA file contains no data: {Path(path).name}")
    return PcaFile((dd, g, s, s2), scatter, mean, weights, flags, k, nsamp, smean, inv, loadings)


def read_library_scores(path: Path) -> np.ndarray:
    """Scores of the calibration samples (*.lib, type 0x11): samples x components (deleted skipped)."""
    d = Path(path).read_bytes()
    if len(d) < 0x380:
        raise ValueError(f"Not a WinISI score file: {Path(path).name}")
    filetype, n, ndel, ncomp = struct.unpack_from("<4h", d, 0)
    if filetype != 0x11:
        raise ValueError(f"Not a WinISI PCA score file (type {filetype}): {Path(path).name}")
    size = 0x100 + _roundup128(4 * ncomp) + 0x80
    total = min(max(0, n + ndel), (len(d) - 0x380) // size)
    rows = []
    for i in range(total):
        o = 0x380 + i * size
        if d[o + 0x0F]:  # deleted sample
            continue
        rows.append(np.frombuffer(d, "<f4", ncomp, o + 0x100))
    return np.array(rows, dtype=float).reshape(len(rows), ncomp)


def companion_file(eqa_path: Path, ext: str) -> Path | None:
    """File with the base name of the equation file and the extension ext (any case)."""
    eqa_path = Path(eqa_path)
    for candidate in (eqa_path.with_suffix(ext), eqa_path.with_suffix(ext.upper())):
        if candidate.exists():
            return candidate
    for candidate in eqa_path.parent.glob(eqa_path.stem + ".*"):  # case-insensitive file systems
        if candidate.suffix.lower() == ext:
            return candidate
    return None


# ======================================================================= pretreatment
def _scatter(x: np.ndarray, code: int, mean=None, weights=None) -> np.ndarray:
    """MONITOR 3:629a (= GLOBAL 2:e748) on rows of one instrument segment."""
    n = x.shape[1]
    if code < 1 or code > 6 or n < 2:
        return x
    x = x.copy()
    if code in (1, 2):  # SNV: scaled by 1/SD, not centred
        sd = x.std(axis=1, ddof=1, keepdims=True)
        x = np.divide(x, sd, out=x.copy(), where=sd != 0)
    if code in (1, 3):  # detrend: centre, then remove a symmetric quadratic
        x -= x.mean(axis=1, keepdims=True)
        c = (n - 1) * 0.5
        i = np.arange((n + 1) // 2, n)
        t = i - c
        a, b = x[:, i], x[:, n - 1 - i]
        s62, s72 = (t * t).sum(), (t ** 4).sum()
        b1 = ((a - b) * t).sum(axis=1, keepdims=True) / (2.0 * s62) if s62 else 0.0
        b2 = ((a + b) * t * t).sum(axis=1, keepdims=True) / (2.0 * s72) if s72 else 0.0
        tt = np.arange(n) - c
        x -= (b1 + b2 * tt) * tt
    if code in (4, 6):
        mx = x.mean(axis=1, keepdims=True)
        mm = mean.mean()
        ax, bm = x - mx, mean - mm
        sxx = (ax * ax).sum(axis=1, keepdims=True)
        sxm = (ax * bm).sum(axis=1, keepdims=True)
        if code == 4:
            slope = sxm / sxx
            x = x * slope + (mm - slope * mx)
        else:
            slope = sxm / (bm * bm).sum()
            x = (x - (mx - slope * mm)) / slope
    if code == 5:
        mx = (x * weights).sum(axis=1, keepdims=True) / n
        mm = (weights * mean).sum() / n
        ax, bm = x - mx, mean - mm
        sxx = (weights * ax * ax).sum(axis=1, keepdims=True)
        sxm = (weights * bm * ax).sum(axis=1, keepdims=True)
        slope = sxm / sxx
        x = x * slope + (mm - slope * mx)
    return x


def _math(x: np.ndarray, d: int, g: int, s: int, s2: int) -> np.ndarray:
    """MONITOR 3:43c2 / GLOBAL 5:04ac: d gap derivatives x[i]-x[i+g], then two running means."""
    for _ in range(max(0, d)):
        if g <= 0 or x.shape[1] <= g:
            return x[:, :0]
        x = x[:, :-g] - x[:, g:]
    for length in (s, s2):
        if length >= 2:
            if x.shape[1] < length:
                return x[:, :0]
            c = np.cumsum(np.pad(x, ((0, 0), (1, 0))), axis=1)
            x = (c[:, length:] - c[:, :-length]) / length
    return x


def _pretreat(spectra: np.ndarray, segs: list[int], scatter: int, math, mean=None, weights=None):
    """Per segment: scatter correction and math treatment -> list of treated (unshifted) segments."""
    parts, base = [], 0
    for cnt in segs:
        part = spectra[:, base:base + cnt]
        if 1 <= scatter <= 6 and cnt >= 2:
            part = _scatter(part, scatter,
                            None if mean is None else mean[base:base + cnt],
                            None if weights is None else weights[base:base + cnt])
        parts.append(_math(part, *math))
        base += cnt
    return parts


def _flagged(parts: list[np.ndarray], flags: np.ndarray, segs: list[int]) -> np.ndarray:
    """Treated values at the used data points (flag index = segment base + treated index)."""
    cols, base = [], 0
    for cnt, t in zip(segs, parts):
        idx = np.nonzero(flags[base:base + t.shape[1]])[0]
        cols.append(t[:, idx])
        base += cnt
    return np.hstack(cols)


def _shifted(parts: list[np.ndarray], segs: list[int], math) -> np.ndarray:
    """Treated segments placed at the raw data points (moved by half the lost points)."""
    n = parts[0].shape[0]
    out = np.zeros((n, sum(segs)))
    base = 0
    for cnt, t in zip(segs, parts):
        h = (cnt - t.shape[1]) >> 1
        out[:, base + h:base + h + t.shape[1]] = t
        base += cnt
    return out


# ======================================================================= prediction
@dataclass
class PredictionResult:
    name: str
    values: np.ndarray
    gh: np.ndarray
    nh: np.ndarray


def predict(eqa: EquationFile, spectra: np.ndarray, pca: PcaFile | None = None,
            library: np.ndarray | None = None) -> list[PredictionResult]:
    """spectra: samples x eqa.npoints (same wavelengths as the equation file)."""
    spectra = np.asarray(spectra, dtype=float)
    segs = eqa.segments
    nsamp = spectra.shape[0]
    nan = np.full(nsamp, np.nan)

    gh_pca = nh_lib = None
    if pca is not None:
        if len(pca.flags) != eqa.npoints:
            raise ValueError("The PCA file does not fit the equation file (different number of data points).")
        x = _flagged(_pretreat(spectra, segs, pca.scatter, pca.math, pca.mean, pca.weights), pca.flags, segs)
        if x.shape[1] != pca.loadings.shape[1]:
            raise ValueError("The PCA file does not fit its data point selection.")
        scores = x @ pca.loadings[:pca.k].T                       # raw scores L*x
        gh_pca = ((scores - pca.score_mean) ** 2 * pca.score_inv).sum(axis=1) * pca.factor
        if library is not None and len(library):
            lib = library[:, :pca.k]
            nh_lib = np.empty(nsamp)
            for i in range(nsamp):  # closest calibration sample
                nh_lib[i] = (((lib - scores[i]) ** 2) * pca.score_inv).sum(axis=1).min() * pca.factor

    results = []
    for eq in eqa.equations:
        if eq.type == 1:
            x = _flagged(_pretreat(spectra, segs, eq.scatter, eq.math, eq.mean, eq.weights), eq.flags, segs)
            values = eq.b0 + x @ eq.coef[:x.shape[1]]
            gh = gh_pca if gh_pca is not None else nan
        else:
            cache: dict = {}
            xs = np.empty((nsamp, len(eq.terms)))
            for k, term in enumerate(eq.terms):
                m = tuple(term["math"])
                if m not in cache:
                    cache[m] = _shifted(_pretreat(spectra, segs, eq.scatter, m, eq.mean, eq.weights), segs, m)
                xs[:, k] = cache[m][:, term["point"]]
            values = eq.b0 + xs @ np.array([t["coef"] for t in eq.terms])
            gh = _mlr_h(eq, xs)
        results.append(PredictionResult(eq.name, values, np.asarray(gh, dtype=float),
                                        nh_lib if nh_lib is not None else nan))
    return results


def _mlr_h(eq: Equation, xs: np.ndarray) -> np.ndarray:
    """MONITOR 3:4f4c / 3:53d4: H = (D2 + 1/N) * N / (terms + 1), 0 if D2 <= 0."""
    k = len(eq.terms)
    d2 = np.zeros(xs.shape[0])
    for i, term in enumerate(eq.terms):
        centred = xs[:, :i + 1] - np.array([t["mean"] for t in eq.terms[:i + 1]])
        d2 += (centred @ term["C"]) ** 2
    if eq.n <= 0 or k <= 0:
        return np.zeros_like(d2)
    return np.where(d2 > 0, (d2 + 1.0 / eq.n) * (eq.n / (k + 1.0)), 0.0)


def match_wavelengths(eqa: EquationFile, axis: list[float]) -> list[int]:
    """Index into axis for every wavelength of the equation file; ValueError if one is missing."""
    xs = np.asarray(axis, dtype=float)
    if xs.size == 0:
        raise ValueError("The data set has no spectra.")
    steps = np.abs(np.diff(eqa.wavelengths))
    steps = steps[steps > 0]
    tol = 0.25 * steps.min() if steps.size else 0.01
    idx = np.abs(xs[None, :] - eqa.wavelengths[:, None]).argmin(axis=1)
    missing = np.abs(xs[idx] - eqa.wavelengths) > tol
    if missing.any() or len(set(idx.tolist())) != len(idx):
        raise ValueError(
            "The spectra of the data set do not fit the equation file.\n\n"
            f"Equation file: {eqa.npoints} data points, {eqa.wavelengths[0]:g}-{eqa.wavelengths[-1]:g}\n"
            f"Data set: {xs.size} data points, {xs[0]:g}-{xs[-1]:g}\n\n"
            "Both must be measured with the same wavelengths (instrument).")
    return idx.tolist()
