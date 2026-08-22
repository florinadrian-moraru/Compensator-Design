"""
compensator_core.py -- headless port of the original MyCompensator_V2 desktop
application.

Pure numpy/scipy. No GUI, no separate runtime, no licence.

DEFECT HANDLING
---------------
Every function that can reproduce a defect of the original takes `strict_legacy`.

    strict_legacy=False  (DEFAULT)  corrected behaviour
    strict_legacy=True              bit-for-bit reproduction of the original,
                                    for side-by-side validation against the
                                    original application

Each correction is tagged  # FIX Dn  and described in CHANGELOG.md.

Units: SI throughout (Hz, s, ohm, F, S). Engineering-unit scaling (kHz, us,
kohm, mA/V, nF) belongs in the GUI layer, as in the original.
"""

from __future__ import annotations

import warnings as _warnings
from dataclasses import dataclass, field
from enum import Enum

import numpy as np
from scipy.signal import cont2discrete

TWO_PI = 2.0 * np.pi


# --------------------------------------------------------------------------
# Enumerations mirroring the original app's button groups
# --------------------------------------------------------------------------

class ErrorAmp(Enum):
    OPAMP = "Opamp"
    OTA = "OTA"


class CompType(Enum):
    TYPE2 = "Type 2"
    TYPE3 = "Type 3"


class Domain(Enum):
    ANALOG = "Analog"
    DIGITAL = "Digital"


class PhaseFormat(Enum):
    """Phase convention of the imported plant data.

    LT/QSpice data carries the extra -90 deg that the k-factor formula expects
    to remove; Bode 100 data does not.
    """
    LT_QSPICE = "LT/Qspice Phase"
    BODE100 = "Bode100 Phase"


class PlantSource(Enum):
    OWN_MEASURE = "Own Measure"
    AUTO_MEASURE = "Auto Measure"


class FileFormat(Enum):
    FREQ_COMPLEX = "Freq ComplexData"
    FREQ_GAIN_PHASE = "Freq Gain Phase"


# --------------------------------------------------------------------------
# Result containers
# --------------------------------------------------------------------------

@dataclass
class PoleZero:
    """Compensator singularities in rad/s. wz2/wp3 are None for Type 2."""
    wp0: float
    wz1: float
    wp2: float
    wz2: float | None = None
    wp3: float | None = None

    def as_hz(self) -> dict:
        d = {"fp0": self.wp0 / TWO_PI, "fz1": self.wz1 / TWO_PI,
             "fp2": self.wp2 / TWO_PI}
        if self.wz2 is not None:
            d["fz2"] = self.wz2 / TWO_PI
        if self.wp3 is not None:
            d["fp3"] = self.wp3 / TWO_PI
        return d

    def to_tf(self) -> tuple[np.ndarray, np.ndarray]:
        """Continuous (num, den), descending powers of s.

        H(s) = (wp0/s) * PROD(1 + s/wz_i) / PROD(1 + s/wp_j)
        """
        num = np.array([1.0])
        for wz in (self.wz1, self.wz2):
            if wz is not None:
                num = np.convolve(num, [1.0 / wz, 1.0])
        num = num * self.wp0

        den = np.array([1.0, 0.0])
        for wp in (self.wp2, self.wp3):
            if wp is not None:
                den = np.convolve(den, [1.0 / wp, 1.0])
        return num, den


@dataclass
class Components:
    values: dict = field(default_factory=dict)

    def __getitem__(self, k):
        return self.values[k]

    def formatted(self) -> list[str]:
        order = ["C2", "C1", "R2", "R3", "C3"]
        return [f"{k} = {self.values[k]:g}" for k in order if k in self.values]


@dataclass
class DiscreteCoeffs:
    """Difference-equation coefficients.

    y[n] = B0*x[n] + B1*x[n-1] + B2*x[n-2] + B3*x[n-3]
                   + A1*y[n-1] + A2*y[n-2] + A3*y[n-3]

    The A terms are ADDED: the denominator is negated on export, matching the
    original so existing firmware drops in unchanged.
    """
    B: np.ndarray
    A: np.ndarray
    Ts: float

    def as_defines(self, digits: int = 15,
                   pad_to: int | None = None) -> list[str]:
        B = list(self.B)
        A = list(self.A)
        if pad_to is not None:
            B += [0.0] * (pad_to - len(B))
            A += [0.0] * (pad_to - len(A))
        out = [f"#define B{i} ({v:.{digits}f})" for i, v in enumerate(B)]
        out += [f"#define A{i} ({v:.{digits}f})"
                for i, v in enumerate(A) if i >= 1]
        return out


@dataclass
class DesignResult:
    K: float
    boost_deg: float
    pz: PoleZero
    components: Components | None
    discrete: DiscreteCoeffs | None
    phase_loss_deg: float
    Gdiv: float | None
    warnings: list = field(default_factory=list)

    @property
    def realisable(self) -> bool:
        return not any(w.severity is Severity.CRITICAL for w in self.warnings)


class CompensatorWarning(UserWarning):
    """Raised through the `warnings` module for realisability problems."""


class Severity(Enum):
    WARNING = "warning"      # degraded, still usable
    CRITICAL = "critical"    # not realisable as designed


@dataclass
class DesignWarning:
    code: str
    severity: Severity
    message: str

    def __str__(self) -> str:
        return f"[{self.severity.value.upper()}] {self.code}: {self.message}"


@dataclass
class Margin:
    """A stability margin. `value` and `frequency` are NaN when no crossing."""
    value: float
    frequency: float

    @property
    def found(self) -> bool:
        return not (np.isnan(self.value) or np.isnan(self.frequency))


# --------------------------------------------------------------------------
# k-factor
# --------------------------------------------------------------------------

def kfactor_K(boost_deg: float, ctype: CompType) -> float:
    """Type 2: tan(B/2+45). Type 3: tan(B/4+45)^2."""
    if ctype is CompType.TYPE2:
        return np.tan(np.deg2rad(boost_deg / 2.0 + 45.0))
    return np.tan(np.deg2rad(boost_deg / 4.0 + 45.0)) ** 2


def phase_loss_deg(fc: float, Ts: float, T_delay: float) -> float:
    """Sampling + transport phase lag at fc, in degrees.

    180*fc*Ts + 360*fc*T_delay  (the original's algebraically equal form was
    360*fc*(Ts/2) + 360*fc*k*Ts with k = T_delay/Ts).
    """
    return 180.0 * fc * Ts + 360.0 * fc * T_delay


def delay_phase_deg(f, Ts: float, T_delay: float) -> np.ndarray:
    """FIX D2 -- delay lag as a function of frequency, not a constant.

    The original subtracted the scalar value at fc across the whole sweep.
    """
    return 360.0 * np.asarray(f, float) * (Ts / 2.0 + T_delay)


def required_boost(phase_margin_deg: float, plant_phase_deg: float,
                   domain: Domain, phase_format: PhaseFormat,
                   p_loss_deg: float = 0.0) -> float:
    boost = phase_margin_deg - plant_phase_deg
    if phase_format is PhaseFormat.LT_QSPICE:
        boost -= 90.0
    if domain is Domain.DIGITAL:
        boost += p_loss_deg
    return boost


def check_boost(boost_deg: float, ctype: CompType,
                strict_legacy: bool = False) -> None:
    limit = 90.0 if ctype is CompType.TYPE2 else 180.0
    # FIX D9 -- at exactly the limit, K = tan(90 deg) is singular and the
    # component values blow up to infinity. The original tested `> limit`
    # only, so the singular case passed the guard and produced Inf/NaN
    # silently. Reject the limit itself.
    over = boost_deg > limit if strict_legacy else boost_deg >= limit
    if over:
        # FIX D7 -- the original's Type 3 branch named Type 2 in this message.
        raise ValueError(
            f"{ctype.value} cannot reach {limit:g} deg of phase boost "
            f"(required {boost_deg:.2f} deg). Check the phase format setting."
        )
    if boost_deg < 0.0:
        raise ValueError(
            f"Required boost is negative ({boost_deg:.2f} deg). "
            f"Check the phase format setting."
        )


# --------------------------------------------------------------------------
# Pole/zero placement
# --------------------------------------------------------------------------

def place_singularities(fc: float, G_fc: float, K: float, ctype: CompType,
                        amp: ErrorAmp, domain: Domain,
                        strict_legacy: bool = False) -> PoleZero:
    """k-factor placement. G_fc is the LINEAR gain needed at fc."""
    wc = TWO_PI * fc
    if ctype is CompType.TYPE2:
        return PoleZero(wp0=wc * G_fc / K, wz1=wc / K, wp2=wc * K)

    rK = np.sqrt(K)
    if strict_legacy and amp is ErrorAmp.OTA and domain is Domain.ANALOG:
        # D5 -- the original spread the second zero/pole pair by sqrt(0.65) in
        # this one path while every other Type 3 path placed them coincident,
        # so analog and digital OTA Type 3 produced different transfer
        # functions from the same inputs.
        rK2 = np.sqrt(K * 0.65)
        return PoleZero(wp0=wc * G_fc / K, wz1=wc / rK, wp2=wc * rK,
                        wz2=wc / rK2, wp3=wc * rK2)
    # FIX D5 -- coincident, consistent with every other Type 3 path.
    return PoleZero(wp0=wc * G_fc / K, wz1=wc / rK, wp2=wc * rK,
                    wz2=wc / rK, wp3=wc * rK)


# --------------------------------------------------------------------------
# Component synthesis
# --------------------------------------------------------------------------

def components_opamp_type2(fc, G_fc, K, R1) -> Components:
    C2 = 1.0 / (TWO_PI * fc * G_fc * K * R1)
    C1 = C2 * (K ** 2 - 1.0)
    R2 = K / (TWO_PI * fc * C1)
    return Components({"C1": C1, "C2": C2, "R2": R2})


def components_opamp_type3(fc, G_fc, K, R1) -> Components:
    C2 = 1.0 / (TWO_PI * fc * G_fc * R1)
    C1 = C2 * (K - 1.0)
    R2 = np.sqrt(K) / (TWO_PI * fc * C1)
    R3 = R1 / (K - 1.0)
    C3 = 1.0 / (TWO_PI * fc * np.sqrt(K) * R3)
    return Components({"C1": C1, "C2": C2, "R2": R2, "R3": R3, "C3": C3})


def components_ota_type2(fc, G_fc, K, R1, Rb, gm) -> Components:
    fp, fz = K * fc, fc / K
    R2 = (fp * G_fc * (R1 + Rb)) / ((fp - fz) * (Rb * gm))
    C1 = 1.0 / (TWO_PI * R2 * fz)
    C2 = C1 / (TWO_PI * R2 * fp * C1 - 1.0)
    return Components({"C1": C1, "C2": C2, "R2": R2})


def components_ota_type3(fc, G_fc, K, R1, Rb, gm,
                         strict_legacy: bool = False) -> Components:
    """OTA Type 3 network.

    The original had THREE broken equations here (R2, C2, C3); all are
    corrected below. See CHANGELOG.md D1.
    """
    rK = np.sqrt(K)
    wc = TWO_PI * fc

    if strict_legacy:
        rK2 = np.sqrt(K * 0.65)
        fz1, fz2, fp2, fp3 = fc / rK, fc / rK2, fc * rK, fc * rK2
        R2 = G_fc / gm / (Rb / (Rb + R1))       # D1a: missing sqrt(K)/(K-1)
        C1 = 1.0 / (TWO_PI * fz1 * R2)
        C2 = C1 / (TWO_PI * fp2 * C1 + 1.0)     # D1b: missing R2, wrong sign
        C3 = 1.0 / (TWO_PI * fz2 * R1)          # D1c: ignores R3 in the zero
        R3 = 1.0 / (TWO_PI * fp3 * C3)
        return Components({"C1": C1, "C2": C2, "R2": R2, "R3": R3, "C3": C3})

    wz1, wp2 = wc / rK, wc * rK
    wz2, wp3 = wc / rK, wc * rK

    # FIX D1a -- R2 derived from the wp0 = wc*G_fc/K requirement.
    R2 = G_fc * (R1 + Rb) * rK / (Rb * gm * (K - 1.0))
    C1 = 1.0 / (wz1 * R2)
    # FIX D1b -- same form as the working OTA Type 2 equation.
    C2 = C1 / (wp2 * R2 * C1 - 1.0)
    # FIX D1c -- exact solution of wz2 = 1/(C3(R1+R3)) and wp3 = 1/(R3*C3).
    # This closed form is the one the app's own Manual Placement tab uses.
    C3 = (wp3 - wz2) / (R1 * wp3 * wz2)
    R3 = R1 * wz2 / (wp3 - wz2)
    return Components({"C1": C1, "C2": C2, "R2": R2, "R3": R3, "C3": C3})


# --------------------------------------------------------------------------
# Continuous -> discrete
# --------------------------------------------------------------------------

def tustin(num, den, Ts) -> tuple[np.ndarray, np.ndarray]:
    """Bilinear (Tustin) transform, continuous to discrete."""
    dnum, dden, _ = cont2discrete((np.asarray(num, float),
                                   np.asarray(den, float)),
                                  Ts, method="bilinear")
    dnum = np.atleast_1d(np.squeeze(dnum))
    dden = np.atleast_1d(np.squeeze(dden))
    return dnum / dden[0], dden / dden[0]


def discrete_coeffs(num_c, den_c, Ts, Gdiv=None) -> DiscreteCoeffs:
    B, den_d = tustin(num_c, den_c, Ts)
    if Gdiv is not None:
        B = B / Gdiv
    return DiscreteCoeffs(B=B, A=-den_d, Ts=Ts)


# --------------------------------------------------------------------------
# Frequency response
# --------------------------------------------------------------------------

def freqresp_continuous(num, den, f) -> np.ndarray:
    s = 1j * TWO_PI * np.asarray(f, float)
    return np.polyval(num, s) / np.polyval(den, s)


def freqresp_discrete(num_d, den_d, f, Ts) -> np.ndarray:
    z = np.exp(1j * TWO_PI * np.asarray(f, float) * Ts)
    return np.polyval(num_d, z) / np.polyval(den_d, z)


def to_db_deg(H) -> tuple[np.ndarray, np.ndarray]:
    return 20.0 * np.log10(np.abs(H)), np.rad2deg(np.unwrap(np.angle(H)))


# --------------------------------------------------------------------------
# Design entry point
# --------------------------------------------------------------------------

def design(fc, plant_gain_db, plant_phase_deg, phase_margin_deg,
           amp: ErrorAmp, ctype: CompType, domain: Domain,
           phase_format: PhaseFormat,
           R1=None, Rb=None, gm=None, Ts=None, T_delay=0.0,
           include_gdiv=False, strict_legacy=False,
           emit_warnings=True) -> DesignResult:
    """One-shot k-factor design. Mirrors CalculatecompensatorButtonPushed."""
    G_fc = 10.0 ** (-plant_gain_db / 20.0)

    p_loss = (phase_loss_deg(fc, Ts, T_delay)
              if domain is Domain.DIGITAL else 0.0)
    boost = required_boost(phase_margin_deg, plant_phase_deg,
                           domain, phase_format, p_loss)
    check_boost(boost, ctype, strict_legacy)

    K = kfactor_K(boost, ctype)
    pz = place_singularities(fc, G_fc, K, ctype, amp, domain, strict_legacy)
    Gdiv = Rb / (R1 + Rb) if (R1 and Rb) else None

    comps = None
    if domain is Domain.ANALOG:
        if amp is ErrorAmp.OPAMP:
            comps = (components_opamp_type2(fc, G_fc, K, R1)
                     if ctype is CompType.TYPE2
                     else components_opamp_type3(fc, G_fc, K, R1))
        else:
            comps = (components_ota_type2(fc, G_fc, K, R1, Rb, gm)
                     if ctype is CompType.TYPE2
                     else components_ota_type3(fc, G_fc, K, R1, Rb, gm,
                                               strict_legacy))

    disc = None
    if domain is Domain.DIGITAL:
        disc = discrete_coeffs(*pz.to_tf(), Ts,
                               Gdiv if include_gdiv else None)

    warns = []
    if domain is Domain.DIGITAL and Ts:
        warns = check_realisability(pz, Ts)
        if emit_warnings:
            for w in warns:
                _warnings.warn(str(w), CompensatorWarning, stacklevel=2)

    return DesignResult(K=K, boost_deg=boost, pz=pz, components=comps,
                        discrete=disc, phase_loss_deg=p_loss, Gdiv=Gdiv,
                        warnings=warns)


def compensator_response(res: DesignResult, f, domain: Domain):
    """Gain [dB] and phase [deg] of the designed compensator over f."""
    if domain is Domain.DIGITAL and res.discrete is not None:
        num_d, den_d = tustin(*res.pz.to_tf(), res.discrete.Ts)
        return to_db_deg(freqresp_discrete(num_d, den_d, f, res.discrete.Ts))
    return to_db_deg(freqresp_continuous(*res.pz.to_tf(), f))


# --------------------------------------------------------------------------
# Open loop and margins
# --------------------------------------------------------------------------

def open_loop(f, plant_gain_db, plant_phase_deg, comp_gain_db, comp_phase_deg,
              domain: Domain, phase_format: PhaseFormat,
              Ts=None, T_delay=0.0, fc=None, strict_legacy=False):
    """Loop gain [dB] and phase [deg], with the 180/90 deg offset folded in.

    Phase margin is then read directly off `phase_ol` at the 0 dB crossing.
    """
    f = np.asarray(f, float)
    offset = 180.0 if phase_format is PhaseFormat.LT_QSPICE else 90.0
    gain_ol = np.asarray(plant_gain_db, float) + np.asarray(comp_gain_db, float)
    phase_ol = (np.asarray(plant_phase_deg, float)
                + np.asarray(comp_phase_deg, float) + offset)

    if domain is Domain.DIGITAL:
        if strict_legacy:
            # D2 -- scalar lag evaluated at fc, applied at every frequency.
            phase_ol = phase_ol - phase_loss_deg(fc, Ts, T_delay)
        else:
            # FIX D2 -- lag grows with frequency.
            phase_ol = phase_ol - delay_phase_deg(f, Ts, T_delay)
    return gain_ol, phase_ol


def _interp_crossing(f, y, i, strict_legacy=False):
    """Frequency of the y=0 crossing in [i, i+1] and the interpolation weight.

    The returned weight `t` is the fraction of the way from index i to i+1,
    so an interpolated quantity is  q[i] + t*(q[i+1] - q[i]).
    """
    y0, y1 = y[i], y[i + 1]
    f0, f1 = f[i], f[i + 1]
    if strict_legacy:
        f_cross = (f1 * y0 - f0 * y1) / (y0 - y1)   # linear in frequency
        w = abs(f0 - f_cross) / abs(f0 - f1)
        return f_cross, w
    # FIX -- interpolate against log10(f); the frequency grid is log-spaced.
    t = y0 / (y0 - y1)
    lf = np.log10(f0) + t * (np.log10(f1) - np.log10(f0))
    return 10.0 ** lf, t


def interp_log(f_grid, y, f_query):
    """Linear interpolation of `y` against log10(frequency).

    Bode data is piecewise-linear in log(f) versus dB and degrees, so a
    straight line in that space is the right interpolant between samples --
    interpolating against linear frequency would sag on a log axis. Queries
    outside the sweep are clamped to the end points.
    """
    f_grid = np.asarray(f_grid, float)
    y = np.asarray(y, float)
    scalar = np.isscalar(f_query)
    fq = np.atleast_1d(np.asarray(f_query, float))
    fq = np.clip(fq, f_grid[0], f_grid[-1])
    out = np.interp(np.log10(fq), np.log10(f_grid), y)
    return float(out[0]) if scalar else out


def nyquist_limit(Ts: float) -> float:
    """Highest frequency at which a discrete response is meaningful."""
    return 0.5 / Ts


def tustin_realised_frequency(f_c: float, Ts: float) -> float:
    """Digital frequency at which Tustin actually places a continuous
    singularity nominally at `f_c`.

    The bilinear transform maps the whole s-plane into the unit circle, so a
    pole above Nyquist is not lost -- it is compressed. On the unit circle
    Omega = (2/Ts)*tan(w*Ts/2), so inverting gives

        f_realised = arctan(pi * f_c * Ts) / (pi * Ts)

    which tends to Nyquist as f_c grows without bound.
    """
    return np.arctan(np.pi * f_c * Ts) / (np.pi * Ts)


def check_realisability(pz: PoleZero, Ts: float) -> list:
    """Flag compensator singularities that the sample rate cannot honour.

    `wp0` is excluded: it is the integrator's gain constant, not a singularity
    location, so Nyquist does not apply to it.
    """
    out = []
    f_nyq = nyquist_limit(Ts)
    for name, f_s in sorted(pz.as_hz().items(), key=lambda kv: kv[1]):
        if name == "fp0":
            continue
        if f_s >= f_nyq:
            f_r = tustin_realised_frequency(f_s, Ts)
            out.append(DesignWarning(
                code=name, severity=Severity.CRITICAL,
                message=(
                    f"{name} = {f_s / 1e3:.3f} kHz is at or above Nyquist "
                    f"({f_nyq / 1e3:.3f} kHz, fs = {1 / Ts / 1e3:.3f} kHz). "
                    f"Tustin compresses it to {f_r / 1e3:.3f} kHz, so the "
                    f"realised response will not match the design. Lower the "
                    f"sampling period, reduce fc, or relax the phase margin."
                )))
        elif f_s >= f_nyq / 2.0:
            f_r = tustin_realised_frequency(f_s, Ts)
            err = 100.0 * (f_r - f_s) / f_s
            out.append(DesignWarning(
                code=name, severity=Severity.WARNING,
                message=(
                    f"{name} = {f_s / 1e3:.3f} kHz is above fs/4 "
                    f"({f_nyq / 2 / 1e3:.3f} kHz). Tustin warping places it at "
                    f"{f_r / 1e3:.3f} kHz ({err:+.2f}%). Consider prewarping "
                    f"or a shorter sampling period."
                )))
    return out


def valid_band(f, domain: Domain, Ts=None) -> np.ndarray:
    """Boolean mask of usable frequencies.

    For a discrete design everything at or above Nyquist is aliased and must
    not be searched for crossings; the original app applied a comparable guard
    on the Manual Placement tab (`Ts_half`) but not on the Auto path.
    """
    f = np.asarray(f, float)
    if domain is Domain.DIGITAL and Ts:
        return f < nyquist_limit(Ts)
    return np.ones_like(f, dtype=bool)


def resonance_points(f0, q, n=161, near=0.05, far=200.0):
    """Frequencies clustered around a resonance at `f0` with quality `q`.

    A pair of quality Q is only f0/Q wide, so a plain log grid can step clean
    over the peak: at Q = 1e5 the resonance is 1.6e-4 Hz wide while a
    10000-point grid spanning six decades has 0.022 Hz spacing there. The
    displayed peak height is then whatever sample happened to fall nearest,
    which is neither the true peak nor reproducible between tools.

    Offsets from f0 are spaced geometrically from `near` to `far` bandwidths,
    so the -3 dB points and the tip are both resolved without spending
    samples far from the feature.
    """
    bw = f0 / max(q, 1e-12)
    d = np.geomspace(near * bw, far * bw, max(2, n // 2))
    pts = np.concatenate([f0 - d[::-1], [f0], f0 + d])
    return pts[pts > 0]


def adaptive_grid(f_lo, f_hi, features=(), base_points=2000, q_threshold=0.75,
                  max_points=400000):
    """Log grid from `f_lo` to `f_hi`, refined around resonant features.

    `features` is an iterable of (f0, Q). Entries with Q at or below
    `q_threshold` are ignored: a real pole or an overdamped pair is already
    resolved by the base grid.
    """
    f_lo, f_hi = float(f_lo), float(f_hi)
    if f_hi <= f_lo:
        raise ValueError("Upper frequency must exceed the lower one.")
    grid = [np.logspace(np.log10(f_lo), np.log10(f_hi), int(base_points))]

    for f0, q in features:
        if f0 is None or q is None or q <= q_threshold:
            continue
        if not (f_lo <= f0 <= f_hi):
            continue
        grid.append(resonance_points(float(f0), float(q)))

    out = np.unique(np.concatenate(grid))
    out = out[(out >= f_lo) & (out <= f_hi)]
    if out.size > max_points:                 # keep the refined points
        keep = np.linspace(0, out.size - 1, max_points).astype(int)
        out = np.unique(out[keep])
    return out


def zero_crossings(f, y):
    """Every zero crossing of `y`, either direction, interpolated in log(f).

    Returned ascending in frequency.
    """
    f = np.asarray(f, float)
    y = np.asarray(y, float)
    out = []
    for i in map(int, np.flatnonzero(np.diff(np.signbit(y)))):
        if y[i] == y[i + 1]:
            continue
        t = y[i] / (y[i] - y[i + 1])
        lf = np.log10(f[i]) + t * (np.log10(f[i + 1]) - np.log10(f[i]))
        out.append(10.0 ** lf)
    return sorted(out)


def step_crossing(crossings, current, direction=1):
    """Next crossing beyond `current`, wrapping around at the ends.

    Wrapping matters: without it only the first crossing is ever reachable,
    which is what the first implementation did.
    """
    if not crossings:
        return None
    if current is None:
        return crossings[0] if direction > 0 else crossings[-1]
    if direction > 0:
        later = [x for x in crossings if x > current * 1.0001]
        return later[0] if later else crossings[0]
    earlier = [x for x in crossings if x < current * 0.9999]
    return earlier[-1] if earlier else crossings[-1]


def _crossings(y):
    """Indices i where y goes from > 0 at i to <= 0 at i+1."""
    y = np.asarray(y, float)
    return np.flatnonzero((y[:-1] > 0.0) & (y[1:] <= 0.0))


def phase_margin(f, gain_ol, phase_ol, strict_legacy=False,
                 domain: Domain = Domain.ANALOG, Ts=None) -> Margin:
    """Phase margin at the 0 dB crossing of the loop gain.

    When the loop crosses 0 dB more than once, the WORST (smallest) margin is
    reported -- that is the one that governs stability.
    """
    f = np.asarray(f, float)
    g = np.asarray(gain_ol, float)
    p = np.asarray(phase_ol, float)

    if strict_legacy:
        # D-PM -- nearest grid point, no interpolation, no band limit.
        i = int(np.argmin(np.abs(g)))
        return Margin(value=float(p[i]), frequency=float(f[i]))

    mask = valid_band(f, domain, Ts)
    f, g, p = f[mask], g[mask], p[mask]
    idx = _crossings(g)
    if idx.size == 0:
        return Margin(np.nan, np.nan)        # FIX D4 -- no crossing, no throw

    best = None
    for i in map(int, idx):
        f_c, t = _interp_crossing(f, g, i)
        m = Margin(value=float(p[i] + t * (p[i + 1] - p[i])),
                   frequency=float(f_c))
        if best is None or m.value < best.value:
            best = m
    return best


def gain_margin(f, gain_ol, phase_ol, strict_legacy=False,
                domain: Domain = Domain.ANALOG, Ts=None) -> Margin:
    """Gain margin at the downward zero crossing of the loop phase.

    With several crossings the worst (highest loop gain) is reported.
    """
    f = np.asarray(f, float)
    g = np.asarray(gain_ol, float)
    p = np.asarray(phase_ol, float)

    if not strict_legacy:
        mask = valid_band(f, domain, Ts)
        f, g, p = f[mask], g[mask], p[mask]

    idx = _crossings(p)
    if idx.size == 0:
        return Margin(np.nan, np.nan)        # FIX D4 -- was indices(1), threw
    i = int(idx[0])

    if strict_legacy:
        f_c, w = _interp_crossing(f, p, i, strict_legacy=True)
        # D3 -- weights transposed: w is the distance FROM f[i], so it should
        # weight g[i+1], not g[i].
        value = g[i] * w + g[i + 1] * (1.0 - w)
        return Margin(value=float(value), frequency=float(f[i]))

    best = None
    for j in map(int, idx):
        f_c, t = _interp_crossing(f, p, j)
        # FIX D3 -- correct weighting, and report the interpolated frequency.
        m = Margin(value=float(g[j] + t * (g[j + 1] - g[j])),
                   frequency=float(f_c))
        if best is None or m.value > best.value:
            best = m
    return best


# --------------------------------------------------------------------------
# Manual placement -- pole/zero <-> component conversions
#
# Mirrors Analog_Opamp_type2_Manual. Two directions:
#   * Standard Components OFF -> user sets fp0/fz1/fp2/fz2/fp3, values derived
#   * Standard Components ON  -> user sets R/C values, singularities derived
# --------------------------------------------------------------------------

def pz_to_components_opamp(pz: PoleZero, R1: float) -> Components:
    """Opamp network values from a pole/zero set."""
    R2 = (R1 * pz.wp0 * pz.wp2) / (pz.wz1 * (pz.wp2 - pz.wz1))
    C2 = pz.wz1 / (R1 * pz.wp0 * pz.wp2)
    C1 = (pz.wp2 - pz.wz1) / (R1 * pz.wp0 * pz.wp2)
    v = {"C1": C1, "C2": C2, "R2": R2}
    if pz.wz2 is not None and pz.wp3 is not None:
        v["C3"] = (pz.wp3 - pz.wz2) / (R1 * pz.wp3 * pz.wz2)
        v["R3"] = (R1 * pz.wz2) / (pz.wp3 - pz.wz2)
    return Components(v)


def pz_to_components_ota(pz: PoleZero, R1: float, Rb: float,
                         gm: float) -> Components:
    """OTA network values from a pole/zero set.

    The Type 3 case was `warning('OTA Type3 are not Implemented')` in the
    original. The input lead network (R3, C3) does not load the gm stage at
    DC, so the same R2/C1/C2 relations hold for Type 2 and Type 3; only the
    R3/C3 pair is added. Verified against the corrected Auto-path OTA Type 3
    equations in test_core.py.
    """
    R2 = (pz.wp2 * pz.wp0 * (R1 + Rb)) / (pz.wz1 * (pz.wp2 - pz.wz1) * (Rb * gm))
    C1 = 1.0 / (R2 * pz.wz1)
    C2 = C1 / (R2 * pz.wp2 * C1 - 1.0)
    v = {"C1": C1, "C2": C2, "R2": R2}
    if pz.wz2 is not None and pz.wp3 is not None:
        v["C3"] = (pz.wp3 - pz.wz2) / (R1 * pz.wp3 * pz.wz2)
        v["R3"] = (R1 * pz.wz2) / (pz.wp3 - pz.wz2)
    return Components(v)


def components_to_pz_opamp(c: Components, R1: float) -> PoleZero:
    C1, C2, R2 = c["C1"], c["C2"], c["R2"]
    pz = PoleZero(wp0=1.0 / (R1 * (C1 + C2)),
                  wz1=1.0 / (R2 * C1),
                  wp2=(C1 + C2) / (R2 * C1 * C2))
    if "C3" in c.values and "R3" in c.values:
        C3, R3 = c["C3"], c["R3"]
        pz.wz2 = 1.0 / (C3 * (R1 + R3))
        pz.wp3 = 1.0 / (R3 * C3)
    return pz


def components_to_pz_ota(c: Components, R1: float, Rb: float,
                         gm: float) -> PoleZero:
    C1, C2, R2 = c["C1"], c["C2"], c["R2"]
    pz = PoleZero(wp0=(Rb * gm) / ((R1 + Rb) * (C1 + C2)),
                  wz1=1.0 / (C1 * R2),
                  wp2=(C1 + C2) / (C1 * C2 * R2))
    if "C3" in c.values and "R3" in c.values:
        C3, R3 = c["C3"], c["R3"]
        pz.wz2 = 1.0 / (C3 * (R1 + R3))
        pz.wp3 = 1.0 / (R3 * C3)
    return pz


def manual_design(pz: PoleZero, amp: ErrorAmp, domain: Domain,
                  R1: float, Rb: float = None, gm: float = None,
                  Ts: float = None, include_gdiv: bool = False,
                  emit_warnings: bool = False) -> DesignResult:
    """Build a DesignResult from a directly-placed pole/zero set."""
    comps = (pz_to_components_opamp(pz, R1) if amp is ErrorAmp.OPAMP
             else pz_to_components_ota(pz, R1, Rb, gm))
    Gdiv = Rb / (R1 + Rb) if (R1 and Rb) else None

    disc = None
    warns = []
    if domain is Domain.DIGITAL and Ts:
        disc = discrete_coeffs(*pz.to_tf(), Ts, Gdiv if include_gdiv else None)
        warns = check_realisability(pz, Ts)
        if emit_warnings:
            for w in warns:
                _warnings.warn(str(w), CompensatorWarning, stacklevel=2)

    return DesignResult(K=float("nan"), boost_deg=float("nan"), pz=pz,
                        components=comps, discrete=disc, phase_loss_deg=0.0,
                        Gdiv=Gdiv, warnings=warns)
