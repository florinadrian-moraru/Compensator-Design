"""
mytf.py -- two-way transfer-function entry for the MyTF tab.

Either direction:

  coefficients -> roots   give N(s) and D(s) coefficient lists, get the pole
                          and zero frequencies (and Q for complex pairs)
  roots -> coefficients   give pole/zero frequencies (and Q), get N(s), D(s)

Factored form used throughout:

    H(s) = G * PROD(1 + s/wz) * PROD(1 + s/(Q*wz) + (s/wz)^2)
           -----------------------------------------------------
           s^k * PROD(1 + s/wp) * PROD(1 + s/(Q*wp) + (s/wp)^2)

`G` is the low-frequency gain, and is the DC gain when there are no
integrators (k = 0).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

TWO_PI = 2.0 * np.pi


class TFError(ValueError):
    """Raised when a transfer function cannot be formed or interpreted."""


@dataclass
class Factor:
    """One real root or one complex-conjugate pair, in frequency terms."""
    f: float                      # Hz; natural frequency for a pair
    q: float | None = None        # None -> real root

    @property
    def is_pair(self) -> bool:
        return self.q is not None

    @property
    def order(self) -> int:
        return 2 if self.is_pair else 1

    def __str__(self) -> str:
        return (f"{self.f:.6g} Hz, Q = {self.q:.4g}" if self.is_pair
                else f"{self.f:.6g} Hz")


@dataclass
class TF:
    gain: float = 1.0             # linear low-frequency gain G
    integrators: int = 0          # k: poles at the origin
    zeros: list = field(default_factory=list)   # list[Factor]
    poles: list = field(default_factory=list)   # list[Factor]

    @property
    def n_order(self) -> int:
        return sum(f.order for f in self.zeros)

    @property
    def d_order(self) -> int:
        return self.integrators + sum(f.order for f in self.poles)

    @property
    def is_proper(self) -> bool:
        return self.n_order <= self.d_order


# --------------------------------------------------------------------------
# roots <-> frequency/Q
# --------------------------------------------------------------------------

def root_to_factor(root: complex, tol: float = 1e-9) -> Factor:
    """One root (or the upper member of a pair) as frequency and Q."""
    root = complex(root)
    if abs(root.imag) <= tol * max(1.0, abs(root)):
        a = -root.real
        if a <= 0:
            raise TFError(
                f"Root at s = {root.real:+.6g} is in the right half-plane or "
                f"at the origin; enter integrators separately.")
        return Factor(f=a / TWO_PI)
    wn = abs(root)
    sigma = -root.real
    if sigma <= 0:
        raise TFError(
            f"Complex root at s = {root:.6g} is not in the left half-plane.")
    return Factor(f=wn / TWO_PI, q=wn / (2.0 * sigma))


def factor_to_roots(fac: Factor) -> list:
    """Frequency/Q back to root(s) in the s-plane."""
    if fac.f <= 0:
        raise TFError("Frequencies must be positive.")
    wn = TWO_PI * fac.f
    if not fac.is_pair:
        return [complex(-wn, 0.0)]
    if fac.q <= 0:
        raise TFError("Q must be positive.")
    sigma = wn / (2.0 * fac.q)
    disc = sigma ** 2 - wn ** 2
    if disc >= 0:                       # Q <= 0.5 -> two real roots
        r = np.sqrt(disc)
        return [complex(-sigma + r, 0.0), complex(-sigma - r, 0.0)]
    wd = np.sqrt(-disc)
    return [complex(-sigma, wd), complex(-sigma, -wd)]


def group_roots(roots, tol: float = 1e-7) -> list:
    """Collapse conjugate pairs into single Factors, sorted by frequency."""
    remaining = [complex(r) for r in roots]
    out = []
    while remaining:
        r = remaining.pop(0)
        if abs(r.imag) <= tol * max(1.0, abs(r)):
            out.append(root_to_factor(r))
            continue
        mate = min(range(len(remaining)),
                   key=lambda i: abs(remaining[i] - r.conjugate()),
                   default=None)
        if mate is None or abs(remaining[mate] - r.conjugate()) > \
                tol * max(1.0, abs(r)):
            raise TFError(
                f"Complex root {r:.6g} has no conjugate partner; the "
                f"coefficients do not describe a real-valued system.")
        remaining.pop(mate)
        out.append(root_to_factor(r))
    return sorted(out, key=lambda f: f.f)


# --------------------------------------------------------------------------
# coefficients -> factored form
# --------------------------------------------------------------------------

def _trim(c):
    c = np.asarray(c, float)
    nz = np.flatnonzero(np.abs(c) > 0)
    if nz.size == 0:
        raise TFError("A polynomial cannot be all zeros.")
    return c[nz[0]:]


def from_coefficients(num, den) -> TF:
    """Coefficient lists (descending powers of s) to factored form."""
    num, den = _trim(num), _trim(den)

    # Poles at the origin show up as trailing zeros in the denominator.
    k = 0
    while den.size > 1 and den[-1] == 0.0:
        den = den[:-1]
        k += 1
    if num[-1] == 0.0 and k:
        raise TFError(
            "Numerator and denominator share a factor of s. Cancel it before "
            "entering the coefficients.")

    zroots = np.roots(num) if num.size > 1 else []
    proots = np.roots(den) if den.size > 1 else []
    zeros, poles = group_roots(zroots), group_roots(proots)

    # G is the low-frequency gain of the factored form, in which every factor
    # tends to 1 as s -> 0, so it is the ratio of the constant terms.
    gain = float(num[-1] / den[-1])
    return TF(gain=gain, integrators=k, zeros=zeros, poles=poles)


# --------------------------------------------------------------------------
# factored form -> coefficients
# --------------------------------------------------------------------------

def _poly_from_factors(factors) -> np.ndarray:
    """Product of (1 + s/w) and (1 + s/(Qw) + (s/w)^2), descending powers."""
    p = np.array([1.0])
    for fac in factors:
        w = TWO_PI * fac.f
        term = ([1.0 / w ** 2, 1.0 / (fac.q * w), 1.0] if fac.is_pair
                else [1.0 / w, 1.0])
        p = np.convolve(p, term)
    return p


def to_coefficients(tf: TF) -> tuple:
    """Factored form to (num, den) coefficient arrays, descending powers."""
    num = tf.gain * _poly_from_factors(tf.zeros)
    den = _poly_from_factors(tf.poles)
    if tf.integrators:
        den = np.concatenate([den, np.zeros(tf.integrators)])
    return num, den


# --------------------------------------------------------------------------
# evaluation
# --------------------------------------------------------------------------

def plot_grid(tf: TF, centre: float, decades: int = 3, base_points=2000):
    """Frequency grid for `tf`, refined around every resonant pole and zero."""
    from compensator_core import adaptive_grid
    lo = centre / 10 ** decades
    hi = centre * 10 ** decades
    feats = [(fac.f, fac.q) for fac in list(tf.poles) + list(tf.zeros)
             if fac.is_pair]
    # A high-Q feature can sit outside the requested window; widen so it is
    # not silently cropped out of the plot.
    for f0, q in feats:
        if f0 > 0:
            lo, hi = min(lo, f0 / 3.0), max(hi, f0 * 3.0)
    return adaptive_grid(lo, hi, feats, base_points=base_points)


def response(tf: TF, f):
    """Gain [dB] and phase [deg] over frequency."""
    num, den = to_coefficients(tf)
    s = 1j * TWO_PI * np.asarray(f, float)
    h = np.polyval(num, s) / np.polyval(den, s)
    return (20.0 * np.log10(np.abs(h)),
            np.rad2deg(np.unwrap(np.angle(h))))


def describe(tf: TF) -> list:
    """Human-readable summary for the output pane."""
    lines = [f"Low-frequency gain  G = {tf.gain:.6g} "
             f"({20 * np.log10(abs(tf.gain)):.4f} dB)" if tf.gain
             else "Low-frequency gain  G = 0"]
    if tf.integrators:
        lines.append(f"Integrators         s^-{tf.integrators}")
    lines.append(f"Order               N(s) = {tf.n_order}, "
                 f"D(s) = {tf.d_order}"
                 + ("" if tf.is_proper else "   [improper]"))
    lines.append("")
    lines.append("Zeros")
    lines += [f"  {f}" for f in tf.zeros] or ["  (none)"]
    lines.append("Poles")
    if tf.integrators:
        lines.append(f"  0 Hz (x{tf.integrators}, integrator)")
    lines += [f"  {f}" for f in tf.poles] or ["  (none)"]
    return lines


def format_polynomial(coeffs, var="s") -> str:
    """Coefficients as a readable polynomial string."""
    c = np.asarray(coeffs, float)
    n = c.size - 1
    parts = []
    for i, a in enumerate(c):
        if a == 0.0:
            continue
        p = n - i
        term = f"{a:.6g}"
        if p == 1:
            term += f"·{var}"
        elif p > 1:
            term += f"·{var}^{p}"
        parts.append(term)
    return " + ".join(parts).replace("+ -", "- ") if parts else "0"
