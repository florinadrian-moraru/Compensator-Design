"""Engineering-unit formatting and parsing."""
import numpy as np
import pytest

from compensator_core import Components
from units import (
    fmt_eng, fmt_farad, fmt_hz, fmt_num, fmt_ohm, format_components,
    parse_farad, parse_hz, parse_ohm, parse_seconds, parse_siemens,
    scale_for_display, HZ_PREFIXES, HZ_PREFIXES_NO_MILLI, OHM_PREFIXES,
)


@pytest.mark.parametrize("v,expect", [
    (71.1951, "71.1951 Hz"), (286.6356, "286.636 Hz"),
    (31398.748, "31.3987 kHz"), (1.2e6, "1.2 MHz"),
    (2.5e9, "2.5 GHz"), (0.5, "0.5 Hz"),
])
def test_frequency_formatting(v, expect):
    assert fmt_hz(v) == expect


@pytest.mark.parametrize("v,expect", [
    (2506.7, "2.5067 kR"), (156524.0, "156.52 kR"),
    (1.2e6, "1.2 MR"), (47.0, "47 R"), (0.47, "470 mR"),
])
def test_resistance_formatting(v, expect):
    assert fmt_ohm(v) == expect


@pytest.mark.parametrize("v,expect", [
    (2.04074e-9, "2.0407 nF"), (2.21507e-7, "221.51 nF"),
    (1.36119e-11, "13.612 pF"), (4.7e-6, "4.7 uF"), (1e-3, "1 mF"),
])
def test_capacitance_formatting(v, expect):
    assert fmt_farad(v) == expect


def test_frequency_never_uses_sub_hz_prefixes():
    """A 0.5 Hz pole must not come out as 500 mHz."""
    assert "m" not in fmt_hz(0.5)


def test_capacitance_never_uses_kilo():
    assert fmt_farad(1e4).endswith("F") and "k" not in fmt_farad(1e4)


def test_zero_and_nonfinite():
    assert fmt_ohm(0) == "0 R"
    assert fmt_hz(float("nan")) == "\u2014"
    assert fmt_hz(None) == "\u2014"
    assert fmt_hz(np.inf) == "\u2014"


def test_negative_values_keep_their_sign():
    assert fmt_eng(-2500.0, "R").startswith("-2.5 k")


@pytest.mark.parametrize("text,hz", [
    ("2.5k", 2500.0), ("2.5 kHz", 2500.0), ("1200", 1200.0),
    ("1.2 MHz", 1.2e6), ("800 Hz", 800.0), ("1e3", 1000.0),
    ("3,5k", 3500.0), ("2.5K", 2500.0),
])
def test_frequency_parsing(text, hz):
    assert parse_hz(text) == pytest.approx(hz)


@pytest.mark.parametrize("text", ["junk", "", "kHz", "1.2.3", "5 furlongs"])
def test_bad_frequency_text_returns_none(text):
    assert parse_hz(text) is None


def test_parse_and_format_roundtrip():
    for v in (12.3, 999.4, 2500.7, 1.2e6):
        assert parse_hz(fmt_hz(v)) == pytest.approx(v, rel=1e-5)


def test_components_are_formatted_with_units_in_order():
    c = Components({"C1": 2.459e-9, "C2": 7.8906e-11, "R2": 183.53e3})
    out = format_components(c)
    assert [t.split("=")[0].strip() for t in out] == ["C2", "C1", "R2"]
    assert "pF" in out[0] and "nF" in out[1] and "kR" in out[2]


def test_type3_component_set_includes_r3_and_c3():
    c = Components({"C1": 1e-9, "C2": 1e-10, "R2": 1e4,
                    "R3": 2.2e3, "C3": 4.7e-9})
    labels = [t.split("=")[0].strip() for t in format_components(c)]
    assert labels == ["C2", "C1", "R2", "R3", "C3"]


# ---------------------------------------------------------------------------
# fmt_num -- value-field display, trimmed to a few decimals
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("v,expect", [
    (25.0, "25"), (26.703, "26.703"), (26.7031, "26.703"),
    (26.7036, "26.704"), (100.0, "100"), (0.0, "0"), (-0.0, "0"),
    (-25.0, "-25"), (-26.703, "-26.703"), (0.1, "0.1"),
])
def test_fmt_num_trims_trailing_zeros(v, expect):
    assert fmt_num(v) == expect


def test_fmt_num_nonfinite():
    assert fmt_num(float("nan")) == "—"
    assert fmt_num(None) == "—"
    assert fmt_num(np.inf) == "—"


def test_fmt_num_respects_max_decimals():
    assert fmt_num(1.23456, max_decimals=2) == "1.23"
    assert fmt_num(1.0, max_decimals=2) == "1"


# ---------------------------------------------------------------------------
# parse_hz -- extended prefix set (adds milli, on top of the pre-existing
# k / Meg / G support)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,hz", [
    ("10m", 0.01), ("1.2Meg", 1.2e6), ("1.2 Meg", 1.2e6), ("2.5 k", 2500.0),
])
def test_frequency_parsing_milli_and_meg(text, hz):
    assert parse_hz(text) == pytest.approx(hz)


def test_frequency_parsing_bare_capital_m_is_mega_not_milli():
    # Lowercase 'm' is milli; uppercase 'M' (and 'Meg'/'meg') is mega, so a
    # habitual "1MHz" (or bare "1M") keeps meaning a megahertz, while "1mHz"
    # is read literally as a millihertz -- these must not collide.
    assert parse_hz("1M") == pytest.approx(1e6)
    assert parse_hz("1mHz") == pytest.approx(1e-3)


# ---------------------------------------------------------------------------
# parse_ohm / parse_farad / parse_seconds / parse_siemens
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,ohms", [
    ("4.7k", 4700.0), ("4.7 kΩ", 4700.0), ("4.7kR", 4700.0),
    ("1Meg", 1e6), ("10m", 0.01), ("47", 47.0),
])
def test_ohm_parsing(text, ohms):
    assert parse_ohm(text) == pytest.approx(ohms)


@pytest.mark.parametrize("text", ["1u", "1n", "1p"])
def test_ohm_parsing_rejects_prefixes_outside_ohm_set(text):
    assert parse_ohm(text) is None


@pytest.mark.parametrize("text,farads", [
    ("10n", 10e-9), ("10 nF", 10e-9), ("680p", 680e-12), ("1u", 1e-6),
])
def test_farad_parsing(text, farads):
    assert parse_farad(text) == pytest.approx(farads)


@pytest.mark.parametrize("text,seconds", [
    ("5u", 5e-6), ("5 us", 5e-6), ("500p", 500e-12), ("1.5m", 1.5e-3),
])
def test_seconds_parsing(text, seconds):
    assert parse_seconds(text) == pytest.approx(seconds)


def test_seconds_parsing_rejects_kilo():
    assert parse_seconds("1k") is None


@pytest.mark.parametrize("text,av", [("2m", 2e-3), ("2 mA/V", 2e-3)])
def test_siemens_parsing(text, av):
    assert parse_siemens(text) == pytest.approx(av)


# ---------------------------------------------------------------------------
# scale_for_display -- what EngSpinBox shows while the user isn't typing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value,allowed,expect", [
    (10000.0, HZ_PREFIXES, (10.0, "k")),
    (26.703, HZ_PREFIXES, (26.703, "")),
    (0.01, HZ_PREFIXES, (10.0, "m")),
    (5e-6, {"p", "n", "u", "m"}, (5.0, "u")),
    (5e-10, {"p", "n", "u", "m"}, (500.0, "p")),
])
def test_scale_for_display(value, allowed, expect):
    scaled, pre = scale_for_display(value, allowed)
    assert scaled == pytest.approx(expect[0])
    assert pre == expect[1]


def test_scale_for_display_zero():
    assert scale_for_display(0.0, HZ_PREFIXES) == (0.0, "")


def test_scale_for_display_and_parse_roundtrip():
    """What the field shows, if typed back in, must reproduce the value --
    this is the property that keeps a spin box from silently losing a
    sub-milli value (e.g. picoseconds) to fixed-decimal display."""
    from units import parse_eng
    for value in (10000.0, 0.01, 5e-6, 5e-10, 26.703):
        scaled, pre = scale_for_display(value, {"p", "n", "u", "m", "k", "Meg", "G"})
        text = fmt_num(scaled, 6) + pre
        assert parse_eng(text, {"p", "n", "u", "m", "k", "Meg", "G"}) == \
            pytest.approx(value, rel=1e-6)
