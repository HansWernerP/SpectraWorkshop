"""Statistics of Analysis > Validation: predicted against reference values, as the WinISI
program MONITOR (Compare Predicted and Reference Values, MONITOR 4:2eee and report 3:7a46).

Conventions of MONITOR: residual = reference - predicted, bias = mean residual,
SEP = sqrt(mean residual^2), SEP(C) = SD of the residuals, slope = regression of the reference
on the predicted values, bias limit 0.6 * SEC, SEP(C) limit 1.3 * SEC of the equation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# MONITOR control limits (default string of the EXE: mean %, SD %, slope, RSQ, T, GH, NH low/high).
T_LIMIT = 2.5
GH_LIMIT = 3.0
NH_LIMIT = 0.6
MEAN_PCT = 20.0
SD_PCT = 20.0
MIN_SLOPE = 0.90
MIN_RSQ = 0.60


@dataclass
class ValidationStats:
    n: int = 0
    mean_ref: float = math.nan
    mean_pred: float = math.nan
    sd_ref: float = math.nan
    sd_pred: float = math.nan
    sep: float = math.nan
    bias: float = math.nan
    sepc: float = math.nan
    slope: float = math.nan
    intercept: float = math.nan
    rsq: float = math.nan
    mean_gh: float = math.nan
    mean_nh: float = math.nan


def used_mask(ref: np.ndarray, pred: np.ndarray, zero_is_missing: bool = True) -> np.ndarray:
    """Samples with a reference and a predicted value (WinISI: 0 = missing value)."""
    ok = np.isfinite(ref) & np.isfinite(pred)
    if zero_is_missing:
        ok &= (np.abs(ref) >= 1e-5) & (np.abs(pred) >= 1e-5)
    return ok


def validation_stats(ref, pred, gh=None, nh=None) -> ValidationStats:
    """Statistics of the given (already filtered) samples."""
    x, y = np.asarray(ref, float), np.asarray(pred, float)
    st = ValidationStats(n=len(x))
    if st.n == 0:
        return st
    st.mean_ref, st.mean_pred = float(x.mean()), float(y.mean())
    d = x - y
    if gh is not None and np.isfinite(gh).any():
        st.mean_gh = float(np.nanmean(gh))
    if nh is not None and np.isfinite(nh).any():
        st.mean_nh = float(np.nanmean(nh))
    if st.n < 2:
        return st
    st.sd_ref, st.sd_pred = float(x.std(ddof=1)), float(y.std(ddof=1))
    st.sep = float(math.sqrt((d * d).mean()))
    st.bias = float(d.mean())
    st.sepc = float(d.std(ddof=1))
    syy = ((y - st.mean_pred) ** 2).sum()
    sxy = ((y - st.mean_pred) * (x - st.mean_ref)).sum()
    sxx = ((x - st.mean_ref) ** 2).sum()
    st.slope = float(sxy / syy) if syy > 0 else math.nan
    st.intercept = st.mean_ref - st.slope * st.mean_pred if syy > 0 else math.nan
    st.rsq = float(sxy * sxy / (sxx * syy)) if sxx > 0 and syy > 0 else math.nan
    return st


def _f(v: float, width: int = 10, dec: int = 3) -> str:
    return f"{v:{width}.{dec}f}" if v is not None and math.isfinite(v) else " " * (width - 1) + "-"


def _star(flag: bool) -> str:
    return "*" if flag else " "


def report(title: str, ref_name: str, eq_name: str, sec: float, st: ValidationStats,
           rows: list[tuple[str, float, float, float, float]]) -> str:
    """Text report like MONITOR. rows: (sample, reference, predicted, GH, NH) of the used samples."""
    sec_ok = sec is not None and math.isfinite(sec) and sec > 0
    bias_lim = 0.6 * sec if sec_ok else math.nan
    sepc_lim = 1.3 * sec if sec_ok else math.nan
    mean_bad = st.n and abs(st.mean_ref - st.mean_pred) > MEAN_PCT * abs(st.mean_ref) * 0.01
    sd_bad = st.n > 1 and (st.sd_ref - st.sd_pred) > SD_PCT * st.sd_ref * 0.01
    lines = [
        title,
        f"Reference: {ref_name}    Equation: {eq_name}" + (f"    SEC: {sec:.3f}" if sec_ok else ""),
        "",
        f"Samples (N):     {st.n:10d}",
        f"Mean Ref.:       {_f(st.mean_ref)}  {_star(mean_bad)}  Mean Pred.:  {_f(st.mean_pred)}",
        f"SD Ref.:         {_f(st.sd_ref)}  {_star(sd_bad)}  SD Pred.:    {_f(st.sd_pred)}",
        f"SEP:             {_f(st.sep)}",
        f"Bias:            {_f(st.bias)}  {_star(sec_ok and abs(st.bias) > bias_lim)}  Bias Limit:  {_f(bias_lim)}",
        f"SEP(C):          {_f(st.sepc)}  {_star(sec_ok and st.sepc > sepc_lim)}  SEP(C) Lim.: {_f(sepc_lim)}",
        f"Slope:           {_f(st.slope)}  "
        f"{_star(math.isfinite(st.slope) and abs(st.slope - 1.0) > 1.0 - MIN_SLOPE)}"
        f"  Intercept:   {_f(st.intercept)}",
        f"RSQ:             {_f(st.rsq)}  {_star(math.isfinite(st.rsq) and st.rsq < MIN_RSQ)}",
        f"Mean GH:         {_f(st.mean_gh)}  {_star(math.isfinite(st.mean_gh) and st.mean_gh > GH_LIMIT)}"
        f"  Mean NH:     {_f(st.mean_nh)}  {_star(math.isfinite(st.mean_nh) and st.mean_nh > NH_LIMIT)}",
        "",
        "Residual = Reference - Predicted; Bias = mean residual; Slope: Reference on Predicted.",
        f"* = outside the limits (T > {T_LIMIT}, GH > {GH_LIMIT}, NH > {NH_LIMIT}; T = Residual / SEC).",
        "",
        f"{'Sample':<14}{'Ref.':>10}{'Pred.':>10}{'Residual':>11}  {'T':>7}  {'GH':>8}  {'NH':>8}",
    ]
    for sample, x, y, gh, nh in rows:
        r = x - y
        t = r / sec if sec_ok else math.nan
        lines.append(
            f"{str(sample)[:13]:<14}{_f(x)}{_f(y)}{_f(r, 11)}{_star(math.isfinite(t) and abs(t) > T_LIMIT)}"
            f"{_f(t, 7, 2)}  {_f(gh, 8)}{_star(math.isfinite(gh) and gh > GH_LIMIT)}"
            f"{_f(nh, 8)}{_star(math.isfinite(nh) and nh > NH_LIMIT)}")
    return "\n".join(lines)
