"""
units.py -- engineering-unit formatting and parsing.

Frequencies as Hz/kHz/MHz/GHz, resistances as R/kR/MR (schematic shorthand),
capacitances as pF/nF/uF. Kept out of the GUI module so it can be tested
without a Qt event loop.

Two kinds of formatting live here:

* `fmt_eng` / `fmt_hz` / `fmt_ohm` / `fmt_farad` -- auto-scaled engineering
  notation for read-only reports and tables (e.g. "2.5067 kHz").
* `fmt_num` -- plain trimmed-decimal formatting for editable value fields:
  at most `max_decimals` digits after the point, with trailing zeros (and a
  trailing bare point) stripped, so entering 25 shows "25" and entering
  26.703 shows "26.703".

Parsing mirrors this: `parse_eng` is the general engineering-prefix parser
used by every value field that accepts typed shorthand like "2.5k", "10m"
or "1.2 Meg". A single lowercase "m" always means milli (1e-3); mega must
be spelled "M", "Meg" or "meg" -- this keeps milli and mega from colliding
the way a case-insensitive "m"/"M" would. `parse_hz` is kept as the
long-standing frequency-specific convenience wrapper.
"""

from __future__ import annotations

import re

import numpy as np


_PREFIXES = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""),
             (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")]


def fmt_eng(value, unit="", sig=5, lo=None, hi=None):
    """Value with an engineering prefix, e.g. 2.5067 kR, 21.507 nF, 31.4 kHz.

    `lo`/`hi` clamp which prefixes may be used, so frequencies never come out
    in mHz and capacitances never in kF.
    """
    if value is None or not np.isfinite(value):
        return "—"
    if value == 0:
        return f"0 {unit}".strip()
    a = abs(value)
    for scale, pre in _PREFIXES:
        if lo is not None and scale < lo:
            continue
        if hi is not None and scale > hi:
            continue
        if a >= scale:
            break
    else:
        scale, pre = (lo, dict(_PREFIXES).get(lo, "")) if lo else (1.0, "")
    return f"{value / scale:.{sig}g} {pre}{unit}".strip()


def fmt_hz(f):
    """Frequency as Hz / kHz / MHz / GHz."""
    return fmt_eng(f, "Hz", sig=6, lo=1.0, hi=1e9)


def fmt_ohm(r):
    """Resistance as R / kR / MR, matching schematic shorthand."""
    return fmt_eng(r, "R", sig=5, lo=1e-3, hi=1e9)


def fmt_farad(c):
    """Capacitance as pF / nF / uF / mF / F."""
    return fmt_eng(c, "F", sig=5, lo=1e-12, hi=1.0)


def fmt_num(value, max_decimals=3):
    """Plain value, at most `max_decimals` decimal digits, no trailing zeros.

    25 -> "25"; 26.703 -> "26.703"; 26.7031 -> "26.703" (rounded, not
    truncated); -0.0 -> "0". Meant for editable value fields and readouts,
    as opposed to `fmt_eng`'s auto-scaled engineering notation.
    """
    if value is None or not np.isfinite(value):
        return "—"
    s = f"{value:.{max_decimals}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("", "-", "-0"):
        s = "0"
    return s


def scale_for_display(value, allowed):
    """Pick the best-fit engineering prefix for `value` from `allowed`
    (plus the always-available bare/no-prefix tier), returning
    (scaled_value, prefix_letter).

    Used for value-field display rather than `fmt_eng`'s free-standing
    reports: a spin box storing raw seconds needs this to show "5u"
    instead of the always-zero "0.000" that capping a base-SI value at a
    few decimal places would otherwise produce for a 5-microsecond value.
    """
    if value == 0 or not np.isfinite(value):
        return value, ""
    # 'Meg' (not fmt_eng's 'M') to match the typed-shorthand vocabulary
    # these fields accept, so a round-tripped value reads back unambiguously.
    tiers = [(1e9, "G"), (1e6, "Meg"), (1e3, "k"), (1.0, ""),
             (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")]
    usable = [(s, p) for s, p in tiers if p == "" or p in allowed]
    a = abs(value)
    for scale, pre in usable:
        if a >= scale:
            return value / scale, pre
    scale, pre = usable[-1]
    return value / scale, pre


_COMPONENT_UNITS = {"C1": fmt_farad, "C2": fmt_farad, "C3": fmt_farad,
                    "R1": fmt_ohm, "R2": fmt_ohm, "R3": fmt_ohm,
                    "Rb": fmt_ohm}


def format_components(comps):
    """Component values with engineering units, in the original's order."""
    order = ["C2", "C1", "R2", "R3", "C3"]
    out = []
    for k in order:
        if k in comps.values:
            fn = _COMPONENT_UNITS.get(k, lambda v: f"{v:g}")
            out.append(f"{k:<3} = {fn(comps.values[k])}")
    return out


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_PREFIX_VALUES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
                   "k": 1e3, "Meg": 1e6, "G": 1e9}

# Prefix tokens accepted by each physical quantity's value fields.
HZ_PREFIXES = {"m", "k", "Meg", "G"}          # frequency: mHz..GHz
HZ_PREFIXES_NO_MILLI = {"k", "Meg", "G"}      # plot-centre frequency fields
SECONDS_PREFIXES = {"p", "n", "u", "m"}       # sampling period, time delay
OHM_PREFIXES = {"m", "k", "Meg", "G"}         # resistances
FARAD_PREFIXES = {"p", "n", "u", "m"}         # capacitances
SIEMENS_PREFIXES = {"p", "n", "u", "m"}       # transconductance (A/V)

_SUFFIX_RE = re.compile(r"^([-+0-9.eE]+)\s*([a-zA-ZµΩ/]*)$")


def _strip_unit_name(suffix, unit_names):
    """Remove a trailing known unit name (e.g. 'Hz') from a prefix token,
    matched case-insensitively, longest name first. What's left is just the
    prefix letters (e.g. 'kHz' -> 'k', 'MHz' -> 'M', 'Hz' -> '')."""
    for name in sorted(unit_names, key=len, reverse=True):
        if name and suffix.lower().endswith(name.lower()):
            return suffix[: len(suffix) - len(name)]
    return suffix


def _prefix_multiplier(suffix, allowed):
    """`suffix` is prefix-only text (unit name already stripped). Returns
    the multiplier if `suffix` names a prefix in `allowed`, else None.
    The empty prefix (no scaling) is always accepted."""
    if suffix == "":
        return 1.0
    if suffix == "m":                                   # milli, exact case
        return _PREFIX_VALUES["m"] if "m" in allowed else None
    if suffix in ("M", "Meg") or suffix.lower() == "meg":  # mega
        return _PREFIX_VALUES["Meg"] if "Meg" in allowed else None
    low = suffix.lower()
    if low in ("u", "µ") and "u" in allowed:
        return _PREFIX_VALUES["u"]
    if low == "k" and "k" in allowed:
        return _PREFIX_VALUES["k"]
    if low == "g" and "G" in allowed:
        return _PREFIX_VALUES["G"]
    if low == "n" and "n" in allowed:
        return _PREFIX_VALUES["n"]
    if low == "p" and "p" in allowed:
        return _PREFIX_VALUES["p"]
    return None


def parse_eng(text, allowed, unit_names=()):
    """Parse a number with an optional engineering-prefix suffix.

    `allowed` lists which prefixes (from p, n, u, m, k, Meg, G) this field
    accepts; a bare number with no prefix is always accepted. `unit_names`
    are unit strings (e.g. "Hz") that may optionally trail the prefix and
    are ignored, matched case-insensitively. Returns the value in base
    units, or None if the text doesn't parse or names a prefix outside
    `allowed`.
    """
    t = str(text).strip().replace(",", ".").replace(" ", " ")
    m = _SUFFIX_RE.match(t)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    suffix = _strip_unit_name(m.group(2), unit_names)
    mul = _prefix_multiplier(suffix, allowed)
    return None if mul is None else v * mul


def parse_hz(text):
    """Read '2.5k', '2.5 kHz', '1200', '1.2 MHz', '10m' (=10 mHz). Returns
    Hz or None."""
    return parse_eng(text, HZ_PREFIXES, ("Hz",))


def parse_ohm(text):
    """Read '4.7k', '4.7 kR', '4.7 kΩ', '10m' (=10 mR). Returns Ohms or
    None."""
    return parse_eng(text, OHM_PREFIXES, ("R", "Ω", "Ohm", "Ohms"))


def parse_farad(text):
    """Read '10n', '10 nF', '680p'. Returns Farads or None."""
    return parse_eng(text, FARAD_PREFIXES, ("F",))


def parse_seconds(text):
    """Read '5u', '5 us', '500p'. Returns seconds or None."""
    return parse_eng(text, SECONDS_PREFIXES, ("s", "sec", "secs"))


def parse_siemens(text):
    """Read '2m', '2 mA/V'. Returns A/V (Siemens) or None."""
    return parse_eng(text, SIEMENS_PREFIXES, ("A/V", "S"))
