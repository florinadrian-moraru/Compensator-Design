"""Round-trip tests for the MyTF conversion engine."""
import numpy as np
import pytest

from mytf import (
    TF, Factor, TFError, describe, factor_to_roots, format_polynomial,
    from_coefficients, group_roots, response, root_to_factor, to_coefficients,
    TWO_PI,
)


def test_real_root_to_frequency():
    f = root_to_factor(complex(-TWO_PI * 1000.0, 0.0))
    assert not f.is_pair and f.f == pytest.approx(1000.0)


def test_complex_pair_to_frequency_and_q():
    wn, q = TWO_PI * 2500.0, 3.0
    sigma = wn / (2 * q)
    wd = np.sqrt(wn ** 2 - sigma ** 2)
    fac = root_to_factor(complex(-sigma, wd))
    assert fac.f == pytest.approx(2500.0)
    assert fac.q == pytest.approx(3.0)


@pytest.mark.parametrize("q", [0.3, 0.5, 0.7071, 1.0, 5.0, 20.0])
def test_factor_root_roundtrip(q):
    """Q <= 0.5 splits into two real roots and must still come back."""
    fac = Factor(f=1234.0, q=q)
    back = group_roots(factor_to_roots(fac))
    if q > 0.5:
        assert len(back) == 1
        assert back[0].f == pytest.approx(1234.0)
        assert back[0].q == pytest.approx(q)
    else:
        assert len(back) == 2
        prod = back[0].f * back[1].f
        assert np.sqrt(prod) == pytest.approx(1234.0, rel=1e-9)


def test_coefficients_to_roots_and_back():
    tf = TF(gain=12.0, integrators=0,
            zeros=[Factor(1e3)],
            poles=[Factor(2e3), Factor(5e3, q=2.5)])
    num, den = to_coefficients(tf)
    back = from_coefficients(num, den)
    assert back.gain == pytest.approx(12.0)
    assert [f.f for f in back.zeros] == pytest.approx([1e3])
    assert [f.f for f in back.poles] == pytest.approx([2e3, 5e3])
    assert back.poles[1].q == pytest.approx(2.5)


def test_integrator_survives_the_roundtrip():
    tf = TF(gain=3.0, integrators=1, zeros=[Factor(500.0)],
            poles=[Factor(8e3)])
    num, den = to_coefficients(tf)
    back = from_coefficients(num, den)
    assert back.integrators == 1
    assert back.gain == pytest.approx(3.0)
    assert back.poles[0].f == pytest.approx(8e3)


def test_two_integrators():
    tf = TF(gain=1.0, integrators=2, poles=[Factor(1e4)])
    back = from_coefficients(*to_coefficients(tf))
    assert back.integrators == 2


def test_response_matches_a_known_single_pole():
    tf = TF(gain=10.0, poles=[Factor(1e3)])
    g, p = response(tf, [1e3])
    assert g[0] == pytest.approx(20 * np.log10(10 / np.sqrt(2)), abs=1e-9)
    assert p[0] == pytest.approx(-45.0, abs=1e-9)


def test_resonant_pair_peaks_at_q_times_gain():
    tf = TF(gain=1.0, poles=[Factor(1e3, q=10.0)])
    g, _ = response(tf, [1e3])
    assert g[0] == pytest.approx(20 * np.log10(10.0), abs=1e-9)


def test_integrator_slope_is_minus_twenty_db_per_decade():
    tf = TF(gain=1.0, integrators=1)
    g, p = response(tf, [100.0, 1000.0])
    assert g[0] - g[1] == pytest.approx(20.0, abs=1e-9)
    assert p[0] == pytest.approx(-90.0, abs=1e-9)


def test_right_half_plane_root_is_rejected():
    with pytest.raises(TFError, match="right half-plane"):
        root_to_factor(complex(TWO_PI * 100.0, 0.0))


def test_unpaired_complex_root_is_rejected():
    with pytest.raises(TFError, match="conjugate"):
        group_roots([complex(-1.0, 2.0), complex(-3.0, 0.0)])


def test_all_zero_polynomial_is_rejected():
    with pytest.raises(TFError):
        from_coefficients([0.0, 0.0], [1.0, 1.0])


def test_shared_factor_of_s_is_reported():
    with pytest.raises(TFError, match="factor of s"):
        from_coefficients([1.0, 0.0], [1.0, 1.0, 0.0])


def test_describe_and_format_are_readable():
    tf = TF(gain=2.0, integrators=1, zeros=[Factor(1e3)],
            poles=[Factor(1e4, q=0.7)])
    text = "\n".join(describe(tf))
    assert "Integrators" in text and "Zeros" in text
    num, den = to_coefficients(tf)
    assert "s^" in format_polynomial(den)


def test_arbitrary_coefficients_are_accepted():
    """A plain polynomial pair the user might type in directly."""
    tf = from_coefficients([1e-4, 1.0], [1e-8, 3e-4, 1.0])
    assert tf.n_order == 1 and tf.d_order == 2
    assert tf.gain == pytest.approx(1.0)


# ==========================================================================
# Adaptive gridding around resonances
# ==========================================================================

from compensator_core import adaptive_grid, resonance_points  # noqa: E402
from mytf import plot_grid  # noqa: E402


@pytest.mark.parametrize("q", [10.0, 1e2, 1e3, 1e4, 1e5, 1e6])
def test_resonant_peak_height_is_recovered(q):
    """Peak of a lone pole pair is G*Q; a plain log grid misses it entirely."""
    tf = TF(gain=1e-6, poles=[Factor(f=15.915494, q=q)])
    f = plot_grid(tf, 100.0, 3)
    g, _ = response(tf, f)
    expected = 20 * np.log10(tf.gain * q)
    assert g.max() == pytest.approx(expected, abs=0.01)


def test_plain_log_grid_would_have_missed_it():
    """Guards the premise: without refinement the error is tens of dB."""
    tf = TF(gain=1e-6, poles=[Factor(f=15.915494, q=1e5)])
    plain = np.logspace(-1, 5, 10000)
    g_plain, _ = response(tf, plain)
    g_fine, _ = response(tf, plot_grid(tf, 100.0, 3))
    assert g_fine.max() - g_plain.max() > 30.0


def test_peak_lands_on_the_natural_frequency():
    tf = TF(gain=1.0, poles=[Factor(f=2500.0, q=500.0)])
    f = plot_grid(tf, 2500.0, 2)
    g, _ = response(tf, f)
    assert f[int(np.argmax(g))] == pytest.approx(2500.0, rel=1e-6)


def test_resonant_zero_notch_is_resolved():
    """A high-Q zero pair is a deep notch; it needs the same treatment."""
    tf = TF(gain=1.0, zeros=[Factor(f=1000.0, q=1e4)],
            poles=[Factor(f=1e5), Factor(f=2e5)])
    f = plot_grid(tf, 1000.0, 3)
    g, _ = response(tf, f)
    assert g.min() < -60.0


def test_grid_is_sorted_unique_and_bounded():
    tf = TF(gain=1.0, poles=[Factor(f=1e3, q=1e4)])
    f = plot_grid(tf, 1e3, 2)
    assert np.all(np.diff(f) > 0)
    assert f[0] > 0


def test_real_poles_do_not_trigger_refinement():
    """No resonance, no extra points."""
    plain = adaptive_grid(10, 1e5, [], base_points=2000)
    withreal = adaptive_grid(10, 1e5, [(1e3, 0.5), (2e3, None)],
                             base_points=2000)
    assert plain.size == withreal.size == 2000


def test_feature_outside_the_window_is_ignored():
    f = adaptive_grid(10, 1e3, [(1e9, 1e4)], base_points=500)
    assert f.size == 500


def test_window_widens_to_include_a_far_resonance():
    """A resonance outside the requested decades must not be cropped away."""
    tf = TF(gain=1.0, poles=[Factor(f=1e6, q=100.0)])
    f = plot_grid(tf, 100.0, 2)          # nominally 1 Hz .. 10 kHz
    assert f[-1] >= 1e6


def test_point_count_stays_bounded():
    feats = [(10.0 ** k, 1e5) for k in range(1, 6)]
    f = adaptive_grid(1, 1e7, feats, base_points=2000, max_points=20000)
    assert f.size <= 20000


def test_resonance_points_straddle_the_centre():
    pts = resonance_points(1000.0, 1e4)
    assert pts.min() < 1000.0 < pts.max()
    assert np.isclose(pts, 1000.0).any()
