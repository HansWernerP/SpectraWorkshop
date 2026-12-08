"""Math treatments (pretreatments) of spectra: SNV, Detrend, Derivative in WinISI and literature form.

All functions work on a matrix y (rows = spectra, columns = points) and return new arrays.
The ISI variants follow the reverse engineered WinISI code (WinISI/Ports/global_py/gcore.py).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

SNV = "snv"
ISI_SNV = "isi_snv"
DETREND = "detrend"
ISI_DETREND = "isi_detrend"
DERIVATIVE = "derivative"

# Order in the list when nothing is saved yet.
KINDS = [SNV, ISI_SNV, DETREND, ISI_DETREND, DERIVATIVE]
NAMES = {
    SNV: "SNV",
    ISI_SNV: "ISI SNV",
    DETREND: "Detrend",
    ISI_DETREND: "ISI Detrend",
    DERIVATIVE: "Derivative",
}
DEFAULT_PARAMS = {
    SNV: [],
    ISI_SNV: [],
    DETREND: [2],              # polynomial order 0..4
    ISI_DETREND: [],
    DERIVATIVE: [1, 4, 4, 1],  # WinISI notation: derivative, gap, smooth, second smooth
}
DESCRIPTIONS = {
    SNV: "Standard normal variate: the mean of each spectrum is subtracted, "
         "then the spectrum is divided by its standard deviation.",
    ISI_SNV: "SNV as in WinISI: each spectrum is only divided by its standard deviation "
             "(the mean is not subtracted).",
    DETREND: "Detrend (Barnes et al. 1989): a polynomial of the chosen order in the wavelength "
             "is fitted to each spectrum and subtracted. Order 0 subtracts the mean, order 1 a line.",
    ISI_DETREND: "Detrend as in WinISI: the mean is subtracted, then a linear and a quadratic term "
                 "in the point index (centered) are fitted separately and subtracted.",
    DERIVATIVE: "Derivative in WinISI notation  D, G, S1, S2:  D times the difference "
                "x[i] - x[i+G] (gap G points), then a moving average over S1 and over S2 points. "
                "1,4,4,1 = first derivative, gap 4, smoothing 4, no second smoothing. "
                "The spectra get shorter by D*G + S1-1 + S2-1 points.",
}
DERIVATIVE_LABELS = ["Derivative", "Gap", "Smooth", "Smooth 2"]
DERIVATIVE_RANGES = [(0, 4), (1, 50), (1, 50), (1, 50)]
DETREND_RANGE = (0, 4)


@dataclass
class Step:
    kind: str
    enabled: bool = False
    params: list[int] = field(default_factory=list)

    def label(self) -> str:
        """Short text, e.g. 'Detrend (order 2)' or 'Derivative 1,4,4,1'."""
        if self.kind == DETREND:
            return f"{NAMES[DETREND]} (order {self.params[0]})"
        if self.kind == DERIVATIVE:
            return f"{NAMES[DERIVATIVE]} {','.join(str(p) for p in self.params)}"
        return NAMES[self.kind]

    def short(self) -> str:
        """Very short text for window titles."""
        if self.kind == DETREND:
            return f"DT{self.params[0]}"
        if self.kind == DERIVATIVE:
            return ",".join(str(p) for p in self.params)
        return {SNV: "SNV", ISI_SNV: "ISI SNV", ISI_DETREND: "ISI DT"}[self.kind]


def default_steps() -> list[Step]:
    return [Step(k, False, list(DEFAULT_PARAMS[k])) for k in KINDS]


# ----------------------------------------------------------------- methods
def snv(y: np.ndarray) -> np.ndarray:
    mean = np.nanmean(y, axis=1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        std = np.nanstd(y, axis=1, ddof=1, keepdims=True)
        out = (y - mean) / std
    out[~np.isfinite(std).ravel() | (std.ravel() == 0)] = np.nan
    return out


def isi_snv(y: np.ndarray) -> np.ndarray:
    """WinISI 'SNV only': x *= 1 / sqrt(sum (x-mean)^2 / (n-1)); the mean stays."""
    with np.errstate(invalid="ignore", divide="ignore"):
        std = np.nanstd(y, axis=1, ddof=1, keepdims=True)
        out = y / std
    # WinISI leaves a spectrum unchanged if its variance is zero.
    flat = (std.ravel() == 0)
    out[flat] = y[flat]
    return out


def _finite_rows(y: np.ndarray) -> np.ndarray:
    return np.isfinite(y).all(axis=1)


def detrend(x: np.ndarray, y: np.ndarray, order: int) -> np.ndarray:
    """Least squares polynomial of the wavelength subtracted from every spectrum."""
    order = max(0, min(int(order), len(x) - 1))
    span = x.max() - x.min()
    t = (x - (x.max() + x.min()) / 2) / (span / 2) if span else np.zeros_like(x)  # scaled to -1..1
    basis = np.vander(t, order + 1, increasing=True)              # points x (order+1)
    out = np.full_like(y, np.nan)
    ok = _finite_rows(y)
    if ok.any():
        coef, *_ = np.linalg.lstsq(basis, y[ok].T, rcond=None)    # (order+1) x rows
        out[ok] = y[ok] - (basis @ coef).T
    return out


def isi_detrend(y: np.ndarray) -> np.ndarray:
    """WinISI 'Detrend only' (2:e748, code 3).

    x -= mean; t = i - (n-1)/2; b1 = sum(x t) / sum(t^2); b2 = sum(x t^2) / sum(t^4);
    x -= (b1 + b2 t) t.  The quadratic term is fitted on its own, not orthogonal to the
    constant, so the result is not exactly a least squares quadratic fit.
    """
    n = y.shape[1]
    if n < 2:
        return y.copy()
    yc = y - np.nanmean(y, axis=1, keepdims=True)
    t = np.arange(n) - (n - 1) * 0.5
    t2 = t * t
    s2, s4 = float(t2.sum()), float((t2 * t2).sum())
    filled = np.where(np.isfinite(yc), yc, 0.0)
    b1 = filled @ t / s2 if s2 else np.zeros(len(y))
    b2 = filled @ t2 / s4 if s4 else np.zeros(len(y))
    return yc - (b1[:, None] + b2[:, None] * t) * t


def _moving_average(a: np.ndarray, width: int, axis: int) -> np.ndarray:
    """Mean of width neighbouring points; the result is width-1 points shorter."""
    if width < 2:
        return a
    n = a.shape[axis]
    if width > n:
        shape = list(a.shape)
        shape[axis] = 0
        return np.empty(shape)
    c = np.cumsum(a, axis=axis, dtype=float)
    c = np.concatenate([np.zeros_like(np.take(c, [0], axis=axis)), c], axis=axis)
    return (np.take(c, range(width, n + 1), axis=axis) - np.take(c, range(0, n - width + 1), axis=axis)) / width


def derivative(x: np.ndarray, y: np.ndarray, d: int, gap: int, smooth: int, smooth2: int):
    """WinISI math treatment D,G,S1,S2 (5:04ac): d times x[i] - x[i+gap], then moving averages.

    The new axis value of a point is the mean of the wavelengths it was computed from.
    """
    gap = max(1, int(gap))
    for _ in range(max(0, int(d))):
        if y.shape[1] <= gap:
            return x[:0], y[:, :0]
        y = y[:, :-gap] - y[:, gap:]
        x = (x[:-gap] + x[gap:]) / 2
    for width in (int(smooth), int(smooth2)):
        y = _moving_average(y, width, axis=1)
        x = _moving_average(x, width, axis=0)
    return x, y


def apply_treatments(x: np.ndarray, y: np.ndarray, steps: list[Step]) -> tuple[np.ndarray, np.ndarray]:
    """Apply the enabled steps in their order."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    for step in steps:
        if not step.enabled:
            continue
        if y.shape[1] == 0:
            break
        if step.kind == SNV:
            y = snv(y)
        elif step.kind == ISI_SNV:
            y = isi_snv(y)
        elif step.kind == DETREND:
            y = detrend(x, y, step.params[0])
        elif step.kind == ISI_DETREND:
            y = isi_detrend(y)
        elif step.kind == DERIVATIVE:
            x, y = derivative(x, y, *step.params)
    return x, y


def describe(steps: list[Step]) -> str:
    """'SNV + 1,4,4,1' for the enabled steps, '' if none."""
    return " + ".join(s.short() for s in steps if s.enabled)
