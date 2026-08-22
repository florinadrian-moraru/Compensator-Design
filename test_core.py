"""Analytical validation of compensator_core -- no reference application needed.

Each test asserts a closed-form property the k-factor method must satisfy,
so correctness is established independently of the original application.
"""
import numpy as np
import pytest

from compensator_core import (
    CompType, Domain, ErrorAmp, PhaseFormat,
    components_opamp_type2, components_opamp_type3,
    components_ota_type2, components_ota_type3,
    compensator_response, design, freqresp_continuous, kfactor_K,
    place_singularities, required_boost, TWO_PI,
)

CASES = [
    # fc,   gain_dB, phase_deg, PM,  amp,             type
    (10e3,  -25.0,  -120.0,     45.0, ErrorAmp.OPAMP, CompType.TYPE2),
    (5e3,   -18.0,  -140.0,     55.0, ErrorAmp.OPAMP, CompType.TYPE3),
    (20e3,  -30.0,  -100.0,     45.0, ErrorAmp.OPAMP, CompType.TYPE2),
    (2e3,   -12.0,  -155.0,     50.0, ErrorAmp.OPAMP, CompType.TYPE3),
]


def _pz_from_components(c, R1, ctype, amp=ErrorAmp.OPAMP, Rb=None, gm=None):
    """Recover pole/zero frequencies from synthesised component values."""
    C1, C2, R2 = c["C1"], c["C2"], c["R2"]
    if amp is ErrorAmp.OPAMP:
        wp0 = 1.0 / (R1 * (C1 + C2))
    else:
        wp0 = (Rb * gm) / ((R1 + Rb) * (C1 + C2))
    out = {"wp0": wp0, "wz1": 1.0 / (R2 * C1), "wp2": (C1 + C2) / (R2 * C1 * C2)}
    if ctype is CompType.TYPE3:
        R3, C3 = c["R3"], c["C3"]
        out["wz2"] = 1.0 / (C3 * (R1 + R3))
        out["wp3"] = 1.0 / (R3 * C3)
    return out


# ---------------------------------------------------------------- properties

@pytest.mark.parametrize("fc,gdb,pdeg,pm,amp,ctype", CASES)
def test_loop_gain_is_unity_at_fc(fc, gdb, pdeg, pm, amp, ctype):
    """Compensator gain at fc must exactly cancel the plant gain."""
    r = design(fc, gdb, pdeg, pm, amp, ctype, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3)
    g, _ = compensator_response(r, [fc], Domain.ANALOG)
    assert g[0] == pytest.approx(-gdb, abs=1e-9)


@pytest.mark.parametrize("fc,gdb,pdeg,pm,amp,ctype", CASES)
def test_phase_boost_delivered_at_fc(fc, gdb, pdeg, pm, amp, ctype):
    """Compensator phase at fc must be -90 deg plus the required boost."""
    r = design(fc, gdb, pdeg, pm, amp, ctype, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3)
    _, ph = compensator_response(r, [fc], Domain.ANALOG)
    assert ph[0] == pytest.approx(-90.0 + r.boost_deg, abs=1e-9)


@pytest.mark.parametrize("fc,gdb,pdeg,pm,amp,ctype", CASES)
def test_phase_is_maximised_at_fc(fc, gdb, pdeg, pm, amp, ctype):
    """k-factor places the phase bump peak exactly on fc."""
    r = design(fc, gdb, pdeg, pm, amp, ctype, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3)
    f = np.logspace(np.log10(fc / 50), np.log10(fc * 50), 200001)
    _, ph = compensator_response(r, f, Domain.ANALOG)
    assert f[int(np.argmax(ph))] == pytest.approx(fc, rel=2e-4)


@pytest.mark.parametrize("fc,gdb,pdeg,pm,amp,ctype", CASES)
def test_closed_loop_phase_margin_is_met(fc, gdb, pdeg, pm, amp, ctype):
    """plant phase + compensator phase + 180 == requested phase margin."""
    r = design(fc, gdb, pdeg, pm, amp, ctype, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3)
    _, ph = compensator_response(r, [fc], Domain.ANALOG)
    assert pdeg + ph[0] + 180.0 == pytest.approx(pm, abs=1e-9)


# ------------------------------------------------- component-set consistency

@pytest.mark.parametrize("ctype", [CompType.TYPE2, CompType.TYPE3])
def test_opamp_components_reproduce_placement(ctype):
    fc, gdb, R1 = 10e3, -25.0, 10e3
    G_fc = 10 ** (-gdb / 20)
    boost = required_boost(45.0, -120.0, Domain.ANALOG, PhaseFormat.LT_QSPICE)
    K = kfactor_K(boost, ctype)
    pz = place_singularities(fc, G_fc, K, ctype, ErrorAmp.OPAMP, Domain.ANALOG)
    c = (components_opamp_type2(fc, G_fc, K, R1) if ctype is CompType.TYPE2
         else components_opamp_type3(fc, G_fc, K, R1))
    got = _pz_from_components(c, R1, ctype)
    for k, v in got.items():
        assert v == pytest.approx(getattr(pz, k), rel=1e-12), k


def test_ota_type2_components_reproduce_placement():
    fc, gdb, R1, Rb, gm = 10e3, -25.0, 10e3, 5e3, 2e-3
    G_fc = 10 ** (-gdb / 20)
    boost = required_boost(45.0, -120.0, Domain.ANALOG, PhaseFormat.LT_QSPICE)
    K = kfactor_K(boost, CompType.TYPE2)
    pz = place_singularities(fc, G_fc, K, CompType.TYPE2, ErrorAmp.OTA,
                             Domain.ANALOG)
    c = components_ota_type2(fc, G_fc, K, R1, Rb, gm)
    got = _pz_from_components(c, R1, CompType.TYPE2, ErrorAmp.OTA, Rb, gm)
    for k, v in got.items():
        assert v == pytest.approx(getattr(pz, k), rel=1e-12), k


def test_ota_type3_original_component_bug_is_reproduced_and_fixable():
    """The as-shipped C2 misplaces the real pole; the corrected form does not."""
    fc, gdb, R1, Rb, gm = 10e3, 25.0, 10e3, 5e3, 2e-3
    G_fc = 10 ** (gdb / 20)
    K = kfactor_K(60.0, CompType.TYPE3)
    target_wp2 = TWO_PI * fc * np.sqrt(K)

    strict = components_ota_type3(fc, G_fc, K, R1, Rb, gm, strict_legacy=True)
    fixed = components_ota_type3(fc, G_fc, K, R1, Rb, gm, strict_legacy=False)

    wp2 = lambda c: (c["C1"] + c["C2"]) / (c["R2"] * c["C1"] * c["C2"])
    assert wp2(strict) != pytest.approx(target_wp2, rel=0.05)   # bug present
    assert wp2(fixed) == pytest.approx(target_wp2, rel=1e-12)   # bug gone


# ------------------------------------------------------------------ discrete

def test_digital_matches_analog_at_low_frequency():
    """Tustin must converge to the continuous response well below Nyquist."""
    fc, gdb, pdeg, pm, Ts = 5e3, -20.0, -130.0, 45.0, 2e-6
    kw = dict(amp=ErrorAmp.OPAMP, ctype=CompType.TYPE2,
              phase_format=PhaseFormat.LT_QSPICE, R1=10e3, Rb=5e3)
    a = design(fc, gdb, pdeg, pm, domain=Domain.ANALOG, Ts=Ts, **kw)
    f = np.array([10.0, 100.0, 1e3])
    ga, pa = compensator_response(a, f, Domain.ANALOG)
    num_c, den_c = a.pz.to_tf()
    from compensator_core import freqresp_discrete, to_db_deg, tustin
    gd, pd = to_db_deg(freqresp_discrete(*tustin(num_c, den_c, Ts), f, Ts))
    assert gd == pytest.approx(ga, abs=0.01)
    assert pd == pytest.approx(pa, abs=0.5)


def test_digital_boost_includes_phase_loss():
    """Digital design must add back the sampling+delay lag."""
    fc, Ts, Td = 10e3, 5e-6, 1e-6
    kw = dict(amp=ErrorAmp.OPAMP, ctype=CompType.TYPE3,
              phase_format=PhaseFormat.LT_QSPICE, R1=10e3, Rb=5e3)
    a = design(fc, -25.0, -120.0, 60.0, domain=Domain.ANALOG, Ts=Ts, **kw)
    d = design(fc, -25.0, -120.0, 60.0, domain=Domain.DIGITAL, Ts=Ts,
               T_delay=Td, **kw)
    expected = 180.0 * fc * Ts + 360.0 * fc * Td
    assert d.phase_loss_deg == pytest.approx(expected)
    assert d.boost_deg - a.boost_deg == pytest.approx(expected)


def test_boost_limits_enforced():
    with pytest.raises(ValueError, match="cannot reach"):
        design(10e3, -25.0, -40.0, 60.0, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.BODE100, R1=10e3)
    with pytest.raises(ValueError, match="negative"):
        design(10e3, -25.0, 80.0, 60.0, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.BODE100, R1=10e3)


def test_phase_format_offset_is_ninety_degrees():
    kw = dict(domain=Domain.ANALOG, p_loss_deg=0.0)
    lt = required_boost(60.0, -120.0, phase_format=PhaseFormat.LT_QSPICE, **kw)
    b100 = required_boost(60.0, -120.0, phase_format=PhaseFormat.BODE100, **kw)
    assert b100 - lt == pytest.approx(90.0)


# ==========================================================================
# Defect fixes -- each asserts the correction AND that strict mode still
# reproduces the original behaviour, so validation against the original app
# stays possible
# ==========================================================================

from compensator_core import (  # noqa: E402
    Margin, delay_phase_deg, gain_margin, open_loop, phase_margin,
    phase_loss_deg,
)

OTA3 = dict(fc=10e3, G_fc=10 ** (25 / 20), R1=10e3, Rb=5e3, gm=2e-3)


def _ota3_singularities(c, R1, Rb, gm):
    C1, C2, R2, R3, C3 = c["C1"], c["C2"], c["R2"], c["R3"], c["C3"]
    return {
        "wp0": (Rb * gm) / ((R1 + Rb) * (C1 + C2)),
        "wz1": 1.0 / (R2 * C1),
        "wp2": (C1 + C2) / (R2 * C1 * C2),
        "wz2": 1.0 / (C3 * (R1 + R3)),
        "wp3": 1.0 / (R3 * C3),
    }


@pytest.mark.parametrize("boost", [30.0, 60.0, 90.0, 120.0])
def test_d1_ota_type3_components_now_exact(boost):
    """All five OTA Type 3 singularities must fall exactly on target."""
    K = kfactor_K(boost, CompType.TYPE3)
    c = components_ota_type3(K=K, strict_legacy=False, **OTA3)
    got = _ota3_singularities(c, OTA3["R1"], OTA3["Rb"], OTA3["gm"])
    want = place_singularities(OTA3["fc"], OTA3["G_fc"], K, CompType.TYPE3,
                               ErrorAmp.OTA, Domain.ANALOG, strict_legacy=False)
    for k, v in got.items():
        assert v == pytest.approx(getattr(want, k), rel=1e-12), k


def test_d1_strict_mode_still_reproduces_all_three_errors():
    K = kfactor_K(60.0, CompType.TYPE3)
    c = components_ota_type3(K=K, strict_legacy=True, **OTA3)
    got = _ota3_singularities(c, OTA3["R1"], OTA3["Rb"], OTA3["gm"])
    want = place_singularities(OTA3["fc"], OTA3["G_fc"], K, CompType.TYPE3,
                               ErrorAmp.OTA, Domain.ANALOG, strict_legacy=True)
    assert got["wp0"] / want.wp0 == pytest.approx(0.86607, rel=1e-4)  # D1a
    assert got["wp2"] / want.wp2 == pytest.approx(0.66670, rel=1e-4)  # D1b
    assert got["wz2"] / want.wz2 == pytest.approx(0.66102, rel=1e-4)  # D1c


def test_d2_delay_phase_is_frequency_dependent():
    fc, Ts, Td = 10e3, 5e-6, 1e-6
    f = np.array([1e3, fc, 1e5])
    lag = delay_phase_deg(f, Ts, Td)
    assert lag[1] == pytest.approx(phase_loss_deg(fc, Ts, Td))  # agrees at fc
    assert lag[0] == pytest.approx(lag[1] / 10.0)               # scales with f
    assert lag[2] == pytest.approx(lag[1] * 10.0)


def test_d2_open_loop_uses_frequency_dependent_lag():
    fc, Ts, Td = 10e3, 5e-6, 1e-6
    f = np.array([1e3, 1e4, 1e5])
    z = np.zeros_like(f)
    kw = dict(domain=Domain.DIGITAL, phase_format=PhaseFormat.LT_QSPICE,
              Ts=Ts, T_delay=Td, fc=fc)
    _, fixed = open_loop(f, z, z, z, z, strict_legacy=False, **kw)
    _, strict = open_loop(f, z, z, z, z, strict_legacy=True, **kw)
    assert np.allclose(strict, strict[0])                # constant, the defect
    assert not np.allclose(fixed, fixed[0])              # varies, corrected
    assert fixed[1] == pytest.approx(strict[1])          # identical at fc


def test_d3_gain_margin_weights_corrected():
    """Asymmetric crossing exposes the transposed weights."""
    f = np.array([1000.0, 2000.0])
    p = np.array([3.0, -1.0])      # crossing 75% of the way along
    g = np.array([0.0, 100.0])
    fixed = gain_margin(f, g, p, strict_legacy=False)
    strict = gain_margin(f, g, p, strict_legacy=True)
    assert fixed.value == pytest.approx(75.0)   # correct: weights g[i+1] by t
    assert strict.value == pytest.approx(25.0)  # original: transposed
    assert f[0] < fixed.frequency < f[1]        # interpolated, not a grid point
    assert strict.frequency == f[0]             # original reported the grid pt


def test_d4_no_crossing_returns_nan_instead_of_raising():
    f = np.logspace(1, 5, 100)
    g = np.full_like(f, -20.0)     # never reaches 0 dB
    p = np.full_like(f, 45.0)      # never crosses 0 deg
    for m in (gain_margin(f, g, p), phase_margin(f, g, p)):
        assert isinstance(m, Margin) and not m.found
        assert np.isnan(m.value) and np.isnan(m.frequency)


def test_d5_analog_and_digital_ota_type3_now_agree():
    K = kfactor_K(60.0, CompType.TYPE3)
    a = place_singularities(10e3, 2.0, K, CompType.TYPE3, ErrorAmp.OTA,
                            Domain.ANALOG, strict_legacy=False)
    d = place_singularities(10e3, 2.0, K, CompType.TYPE3, ErrorAmp.OTA,
                            Domain.DIGITAL, strict_legacy=False)
    assert (a.wz2, a.wp3) == (d.wz2, d.wp3)
    assert a.wz2 == pytest.approx(a.wz1) and a.wp3 == pytest.approx(a.wp2)

    s = place_singularities(10e3, 2.0, K, CompType.TYPE3, ErrorAmp.OTA,
                            Domain.ANALOG, strict_legacy=True)
    assert s.wz2 != pytest.approx(s.wz1)        # the original disagreement


def test_d7_type3_error_message_names_type3():
    with pytest.raises(ValueError, match=r"Type 3 cannot reach 180"):
        design(10e3, -25.0, 0.0, 200.0, ErrorAmp.OPAMP, CompType.TYPE3,
               Domain.ANALOG, PhaseFormat.BODE100, R1=10e3)


def test_margins_on_a_realistic_loop():
    """End-to-end: designed loop must hit the requested crossover and margin."""
    fc, gdb, pdeg, pm = 10e3, -25.0, -120.0, 45.0
    f = np.logspace(np.log10(fc / 100), np.log10(fc * 100), 20001)
    plant_g = np.full_like(f, gdb)
    plant_p = np.full_like(f, pdeg)
    r = design(fc, gdb, pdeg, pm, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.LT_QSPICE, R1=10e3)
    cg, cp = compensator_response(r, f, Domain.ANALOG)
    g_ol, p_ol = open_loop(f, plant_g, plant_p, cg, cp, Domain.ANALOG,
                           PhaseFormat.LT_QSPICE)
    m = phase_margin(f, g_ol, p_ol)
    assert m.found
    assert m.frequency == pytest.approx(fc, rel=1e-3)
    assert m.value == pytest.approx(pm, abs=1e-3)


def test_d9_singular_boost_is_rejected():
    """Boost exactly at the limit gives K = tan(90 deg) = Inf."""
    with pytest.raises(ValueError, match="cannot reach"):
        design(10e3, -25.0, -120.0, 60.0, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.LT_QSPICE, R1=10e3)
    # strict mode lets it through, as the original did, and K blows up
    r = design(10e3, -25.0, -120.0, 60.0, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.LT_QSPICE, R1=10e3,
               strict_legacy=True)
    assert r.boost_deg == pytest.approx(90.0)
    assert r.K > 1e15
    assert r.components["C1"] > 1e3   # ~1.5 MF: physically nonsense


# ==========================================================================
# Nyquist realisability warnings
# ==========================================================================

from compensator_core import (  # noqa: E402
    CompensatorWarning, PoleZero, Severity, check_realisability,
    nyquist_limit, tustin_realised_frequency,
)

DIG = dict(amp=ErrorAmp.OPAMP, ctype=CompType.TYPE2, domain=Domain.DIGITAL,
           phase_format=PhaseFormat.LT_QSPICE, R1=10e3, Rb=5e3,
           emit_warnings=False)


def test_tustin_warping_formula():
    """f_realised must invert Omega = (2/Ts)*tan(w*Ts/2)."""
    Ts = 5e-6
    for f_c in (1e3, 1e4, 1e5, 4.77e5, 1e7):
        f_r = tustin_realised_frequency(f_c, Ts)
        # round-trip through the forward warping relation
        assert (2 / Ts) * np.tan(2 * np.pi * f_r * Ts / 2) == pytest.approx(
            2 * np.pi * f_c, rel=1e-9)
        assert f_r < nyquist_limit(Ts)          # always lands below Nyquist


def test_warping_is_negligible_well_below_nyquist():
    Ts = 5e-6
    assert tustin_realised_frequency(1e3, Ts) == pytest.approx(1e3, rel=1e-3)


def test_critical_warning_when_pole_exceeds_nyquist():
    r = design(10e3, -25.0, -120.0, 45.0, Ts=5e-6, T_delay=1e-6, **DIG)
    assert not r.realisable
    crit = [w for w in r.warnings if w.severity is Severity.CRITICAL]
    assert [w.code for w in crit] == ["fp2"]
    assert "Nyquist" in crit[0].message
    assert "91.5" in crit[0].message          # the realised frequency


def test_no_warning_when_sample_rate_is_adequate():
    r = design(1e3, -25.0, -120.0, 45.0, Ts=1e-6, T_delay=0.0, **DIG)
    assert r.realisable and r.warnings == []


def test_warning_band_between_quarter_fs_and_nyquist():
    Ts = 5e-6
    f_nyq = nyquist_limit(Ts)
    pz = PoleZero(wp0=1.0, wz1=TWO_PI * 1e3,
                  wp2=TWO_PI * (0.7 * f_nyq))     # inside fs/4 .. fs/2
    w = check_realisability(pz, Ts)
    assert len(w) == 1
    assert w[0].code == "fp2" and w[0].severity is Severity.WARNING
    assert "%" in w[0].message                    # quotes the warping error


def test_wp0_is_excluded_from_the_check():
    """fp0 is a gain constant, not a singularity location."""
    Ts = 5e-6
    pz = PoleZero(wp0=TWO_PI * 1e9, wz1=TWO_PI * 100.0, wp2=TWO_PI * 1e3)
    assert check_realisability(pz, Ts) == []


def test_warnings_are_emitted_through_the_warnings_module():
    kw = dict(DIG)
    kw["emit_warnings"] = True
    with pytest.warns(CompensatorWarning, match="Nyquist"):
        design(10e3, -25.0, -120.0, 45.0, Ts=5e-6, T_delay=1e-6, **kw)


def test_analog_designs_are_never_flagged():
    r = design(10e3, -25.0, -120.0, 45.0, ErrorAmp.OPAMP, CompType.TYPE2,
               Domain.ANALOG, PhaseFormat.LT_QSPICE, R1=10e3)
    assert r.warnings == [] and r.realisable


# ==========================================================================
# Manual placement round-trips
# ==========================================================================

from compensator_core import (  # noqa: E402
    components_to_pz_opamp, components_to_pz_ota, manual_design,
    pz_to_components_opamp, pz_to_components_ota,
)

PZ2 = PoleZero(wp0=TWO_PI * 2.0e4, wz1=TWO_PI * 1.3e3, wp2=TWO_PI * 7.6e4)
PZ3 = PoleZero(wp0=TWO_PI * 2.0e4, wz1=TWO_PI * 3.6e3, wp2=TWO_PI * 1.7e4,
               wz2=TWO_PI * 3.6e3, wp3=TWO_PI * 1.7e4)


@pytest.mark.parametrize("pz", [PZ2, PZ3])
def test_opamp_manual_roundtrip(pz):
    R1 = 10e3
    back = components_to_pz_opamp(pz_to_components_opamp(pz, R1), R1)
    for k in ("wp0", "wz1", "wp2", "wz2", "wp3"):
        assert getattr(back, k) == pytest.approx(getattr(pz, k), rel=1e-12) \
            if getattr(pz, k) is not None else getattr(back, k) is None


@pytest.mark.parametrize("pz", [PZ2, PZ3])
def test_ota_manual_roundtrip(pz):
    R1, Rb, gm = 10e3, 5e3, 2e-3
    back = components_to_pz_ota(pz_to_components_ota(pz, R1, Rb, gm),
                                R1, Rb, gm)
    for k in ("wp0", "wz1", "wp2", "wz2", "wp3"):
        assert getattr(back, k) == pytest.approx(getattr(pz, k), rel=1e-12) \
            if getattr(pz, k) is not None else getattr(back, k) is None


def test_ota_type3_manual_agrees_with_corrected_auto_path():
    """The manual OTA formulas must reproduce the fixed Auto-path values."""
    fc, gdb, R1, Rb, gm = 10e3, 25.0, 10e3, 5e3, 2e-3
    G_fc = 10 ** (gdb / 20)
    K = kfactor_K(60.0, CompType.TYPE3)
    pz = place_singularities(fc, G_fc, K, CompType.TYPE3, ErrorAmp.OTA,
                             Domain.ANALOG)
    auto = components_ota_type3(fc, G_fc, K, R1, Rb, gm)
    manual = pz_to_components_ota(pz, R1, Rb, gm)
    for k in ("C1", "C2", "R2", "C3", "R3"):
        assert manual[k] == pytest.approx(auto[k], rel=1e-10), k


def test_manual_design_produces_usable_result():
    r = manual_design(PZ3, ErrorAmp.OPAMP, Domain.DIGITAL, R1=10e3, Rb=5e3,
                      Ts=1e-6)
    assert r.discrete is not None and len(r.discrete.B) == 4
    assert set(r.components.values) == {"C1", "C2", "R2", "C3", "R3"}


# ==========================================================================
# Real-world file import (regression guards from actual exports)
# ==========================================================================

import os  # noqa: E402

from compensator_core import FileFormat  # noqa: E402
from plant_io import PlantImportError, read_plant, sniff  # noqa: E402

SAMPLES = os.path.join(os.path.dirname(__file__), "samples")


def _sample(name):
    p = os.path.join(SAMPLES, name)
    if not os.path.exists(p):
        pytest.skip(f"{name} not present")
    return p


def test_sniff_detects_workbook_despite_csv_extension():
    p = _sample("APM.csv")
    assert sniff(p) == "zip"


def test_workbook_named_csv_is_read_correctly():
    """Regression: the text parser used to scrape digits out of ZIP bytes
    and silently return ~10 nonsense points instead of failing."""
    d = read_plant(_sample("APM.csv"), FileFormat.FREQ_GAIN_PHASE)
    assert d.n_points == 201
    assert d.frequency[0] == pytest.approx(10.0)
    assert d.frequency[-1] == pytest.approx(200000.0)
    assert d.gain_db.max() == pytest.approx(23.75, abs=0.01)
    assert any("workbook" in n for n in d.notes)


def test_workbook_header_overrides_wrong_format_button():
    d = read_plant(_sample("APM.csv"), FileFormat.FREQ_COMPLEX)
    assert "gain [dB]" in d.detected
    assert any("ComplexData" in n for n in d.notes)


@pytest.mark.parametrize("name,n,f0,f1", [
    ("Buck_PS_TF_Qspice.csv", 1001, 100.0, 100000.0),
    ("SEPIC_LTspice_Re_Im.txt", 120, 100.0, 200000.0),
])
def test_tab_plus_comma_cartesian_exports(name, n, f0, f1):
    """QSpice/LTspice 'freq<TAB>re,im' -- the layout the original expected."""
    d = read_plant(_sample(name), FileFormat.FREQ_COMPLEX)
    assert d.n_points == n
    assert d.frequency[0] == pytest.approx(f0)
    assert d.frequency[-1] == pytest.approx(f1)
    assert np.all(np.diff(d.frequency) > 0)
    assert np.isfinite(d.gain_db).all() and np.isfinite(d.phase_deg).all()


def test_binary_file_is_rejected_not_scraped():
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as fh:
        fh.write(b"\x00\x01\x02\x03" + bytes(range(256)) * 20)
        path = fh.name
    try:
        with pytest.raises(PlantImportError, match="binary"):
            read_plant(path, FileFormat.FREQ_GAIN_PHASE)
    finally:
        os.unlink(path)


def test_prose_file_is_rejected():
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write("\n".join(f"line {i} of ordinary prose" for i in range(50)))
        path = fh.name
    try:
        with pytest.raises(PlantImportError):
            read_plant(path, FileFormat.FREQ_GAIN_PHASE)
    finally:
        os.unlink(path)


@pytest.mark.parametrize("name,fmt,fc", [
    ("Buck_PS_TF_Qspice.csv", FileFormat.FREQ_COMPLEX, 2.0e3),
    ("SEPIC_LTspice_Re_Im.txt", FileFormat.FREQ_COMPLEX, 2.0e3),
    ("APM.csv", FileFormat.FREQ_GAIN_PHASE, 300.0),
])
def test_end_to_end_design_on_real_plants(name, fmt, fc):
    """Import -> design -> loop -> margins must hit the requested numbers."""
    d = read_plant(_sample(name), fmt)
    g, p = d.at(fc)
    r = design(fc, g, p, 50.0, ErrorAmp.OPAMP, CompType.TYPE3, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3, Rb=5e3, emit_warnings=False)
    cg, cp = compensator_response(r, d.f_grid, Domain.ANALOG)
    g_ol, p_ol = open_loop(d.f_grid, d.gain_grid, d.phase_grid, cg, cp,
                           Domain.ANALOG, PhaseFormat.LT_QSPICE)
    pm = phase_margin(d.f_grid, g_ol, p_ol)
    assert pm.found
    assert pm.frequency == pytest.approx(fc, rel=2e-3)
    assert pm.value == pytest.approx(50.0, abs=0.05)


# ==========================================================================
# Automatic format / convention detection
# ==========================================================================

from plant_io import detect_layout, detect_phase_convention  # noqa: E402


@pytest.mark.parametrize("name,expect", [
    ("Buck_PS_TF_Qspice.csv", FileFormat.FREQ_COMPLEX),
    ("SEPIC_LTspice_Re_Im.txt", FileFormat.FREQ_COMPLEX),
    ("APM.csv", FileFormat.FREQ_GAIN_PHASE),
    ("bode100_gp.csv", FileFormat.FREQ_GAIN_PHASE),
    ("ltspice_dbdeg.txt", FileFormat.FREQ_GAIN_PHASE),
    ("qspice_cart.csv", FileFormat.FREQ_COMPLEX),
    ("plain_cart.txt", FileFormat.FREQ_COMPLEX),
])
def test_layout_detected_without_user_input(name, expect):
    fmt, reason = detect_layout(_sample(name))
    assert fmt is expect, reason
    assert reason


@pytest.mark.parametrize("name", [
    "Buck_PS_TF_Qspice.csv", "SEPIC_LTspice_Re_Im.txt", "APM.csv",
])
def test_real_plants_detect_as_plain_transfer_functions(name):
    d = read_plant(_sample(name))          # no format argument
    assert d.phase_format is PhaseFormat.LT_QSPICE
    assert d.phase_confident


def _single_pole(n=500):
    f = np.logspace(1, 5, n)
    H = 1.0 / (1.0 + 1j * f / 1e3)
    return f, 20 * np.log10(np.abs(H)), np.rad2deg(np.angle(H))


def test_ninety_degree_offset_is_detected():
    f, g, ph = _single_pole()
    conv, _, ok = detect_phase_convention(f, g, ph)
    assert conv is PhaseFormat.LT_QSPICE and ok
    conv, _, ok = detect_phase_convention(f, g, ph + 90.0)
    assert conv is PhaseFormat.BODE100 and ok


def test_inverting_plant_still_reads_as_transfer_function():
    f, g, ph = _single_pole()
    conv, _, ok = detect_phase_convention(f, g, ph + 180.0)
    assert conv is PhaseFormat.LT_QSPICE and ok


def test_ambiguous_phase_is_flagged_low_confidence():
    f, g, ph = _single_pole()
    conv, _, ok = detect_phase_convention(f, g, ph + 45.0)
    assert not ok and conv is PhaseFormat.LT_QSPICE


def test_detection_works_when_sweep_starts_past_the_first_pole():
    """Bode's relation must classify mid-band, where no asymptote is visible."""
    f = np.logspace(3, 5, 200)                 # starts a decade above the pole
    H = 1.0 / (1.0 + 1j * f / 100.0)
    g, ph = 20 * np.log10(np.abs(H)), np.rad2deg(np.angle(H))
    assert detect_phase_convention(f, g, ph)[0] is PhaseFormat.LT_QSPICE
    assert detect_phase_convention(f, g, ph)[2]
    assert detect_phase_convention(f, g, ph + 90.0)[0] is PhaseFormat.BODE100


def test_octave_spaced_low_end_widens_the_fit_window():
    """Regression: the fallback selected the whole sweep, not the low end."""
    d = read_plant(_sample("SEPIC_LTspice_Re_Im.txt"))
    assert d.phase_confident





# ==========================================================================
# Interpolation between samples
# ==========================================================================

from compensator_core import interp_log  # noqa: E402


def test_interp_log_is_exact_on_a_straight_line_in_log_f():
    """-20 dB/decade must interpolate exactly, at any query frequency."""
    f = np.logspace(1, 5, 9)
    g = -20.0 * np.log10(f / 10.0)
    for fq in (31.6, 250.0, 4321.0, 77777.0):
        assert interp_log(f, g, fq) == pytest.approx(-20 * np.log10(fq / 10),
                                                     abs=1e-9)


def test_interp_log_clamps_outside_the_sweep():
    f = np.logspace(2, 4, 20)
    y = np.linspace(0.0, 10.0, 20)
    assert interp_log(f, y, 1.0) == pytest.approx(y[0])
    assert interp_log(f, y, 1e9) == pytest.approx(y[-1])


def test_interp_log_handles_arrays_and_scalars():
    f = np.logspace(1, 3, 11)
    y = np.linspace(0, 1, 11)
    assert isinstance(interp_log(f, y, 100.0), float)
    assert interp_log(f, y, [50.0, 100.0]).shape == (2,)


def test_plant_at_interpolates_rather_than_snapping():
    """Regression: PlantData.at used the nearest grid point."""
    d = read_plant(_sample("SEPIC_LTspice_Re_Im.txt"))
    i = 40
    fa, fb = d.f_grid[i], d.f_grid[i + 1]
    mid = 10 ** ((np.log10(fa) + np.log10(fb)) / 2)
    g_mid, _ = d.at(mid)
    g_a, g_b = d.gain_grid[i], d.gain_grid[i + 1]
    assert g_mid == pytest.approx((g_a + g_b) / 2, abs=1e-6)
    assert min(g_a, g_b) <= g_mid <= max(g_a, g_b)


def test_plant_at_is_monotonic_across_a_grid_step():
    """No stair-stepping: successive queries must move smoothly."""
    d = read_plant(_sample("Buck_PS_TF_Qspice.csv"))
    fs = np.linspace(1900.0, 2100.0, 200)
    g = np.array([d.at(x)[0] for x in fs])
    assert np.all(np.abs(np.diff(g)) < 0.02)          # no jumps
    assert len(np.unique(g)) > 150                    # not quantised


def test_design_from_interpolated_plant_hits_the_target():
    """A crossover deliberately between samples must still land on target."""
    d = read_plant(_sample("SEPIC_LTspice_Re_Im.txt"))
    fc = 2718.3                                        # not on the raw grid
    g, p = d.at(fc)
    r = design(fc, g, p, 50.0, ErrorAmp.OPAMP, CompType.TYPE3, Domain.ANALOG,
               PhaseFormat.LT_QSPICE, R1=10e3, Rb=5e3, emit_warnings=False)
    cg, cp = compensator_response(r, d.f_grid, Domain.ANALOG)
    g_ol, p_ol = open_loop(d.f_grid, d.gain_grid, d.phase_grid, cg, cp,
                           Domain.ANALOG, PhaseFormat.LT_QSPICE)
    pm = phase_margin(d.f_grid, g_ol, p_ol)
    assert pm.frequency == pytest.approx(fc, rel=2e-3)
    assert pm.value == pytest.approx(50.0, abs=0.05)
