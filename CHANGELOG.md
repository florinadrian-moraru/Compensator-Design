# CHANGELOG — corrections applied in the Python port

All fixes are live by default. Passing `strict_legacy=True` restores the
original behaviour exactly, so the port can still be validated side-by-side
against the original application.

Every fix has a test that asserts both the corrected result **and** that strict
mode still reproduces the original defect. 37 tests, all passing.

---

## D1 — OTA Type 3 component synthesis (three separate errors)

The worst of the batch, and silent: the Bode plot is drawn from the pole/zero
set rather than from the component values, so the curve on screen looked right
while the values you would have built were wrong.

**D1a — `R2` missing a `√K/(K−1)` factor**

```text
R2 = G_fc/gm/(Rb/(Rb+R1))                       % original
```
```python
R2 = G_fc * (R1 + Rb) * rK / (Rb * gm * (K - 1.0))    # fixed
```

Derived from the `wp0 = 2π·fc·G_fc/K` requirement, the same way the working OTA
Type 2 equation is derived. In isolation the shipped form places the integrator
15.5% high (`fc=10 kHz, G_fc=25 dB, R1=10k, Rb=5k, gm=2 mA/V, Boost=60°`).

**D1b — `C2` missing `R2`, and sign inverted**

```text
C2 = C1/(2*pi*fp2*C1 + 1)                       % original
```
```python
C2 = C1 / (wp2 * R2 * C1 - 1.0)                 # fixed
```

Compare the sibling OTA Type 2 line, which is correct:
`C2 = C1/(2*pi*R2*fp*C1 - 1)`. The shipped form yields `C2` about 2× too large
and places the real pole 33% low.

**D1c — `C3` ignores `R3` in the zero**

```text
C3 = 1/(2*pi*fz2*R1);   R3 = 1/(2*pi*fp3*C3)    % original
```
```python
C3 = (wp3 - wz2) / (R1 * wp3 * wz2)             # fixed
R3 = R1 * wz2 / (wp3 - wz2)
```

The zero is at `1/(C3(R1+R3))`, not `1/(C3·R1)`. The shipped form places the
second zero 25% low. The corrected closed form is **the one the app's own
Manual Placement tab already uses** (lines 307–308) — it simply was not used in
the Auto path.

Compounded, the three errors move `wp0` to 0.866×, `wp2` to 0.667× and `wz2` to
0.661× of their targets. After the fix all five singularities land on target to
1e-12 relative, across boosts of 30/60/90/120°.

---

## D2 — Delay phase applied as a constant

`P_loss` is evaluated once at `fc` and was subtracted from the open-loop phase
at every frequency. Transport and sampling lag is proportional to frequency:

```python
delay_phase_deg(f, Ts, T_delay) = 360 * f * (Ts/2 + T_delay)
```

The two agree exactly at `fc` — so the reported phase margin was never wrong —
but the open-loop phase *curve* was flat-shifted instead of tilted, misreporting
the lag by 10× a decade away.

---

## D3 — Gain-margin interpolation weights transposed

```text
GM = gain(idx)*Pondere + gain(idx+1)*(1-Pondere)
```

`Pondere` is the normalised distance **from** `f[i]`, so it should weight
`gain[i+1]`. The error is invisible when the crossing falls mid-interval (the
symmetric case) and grows toward the interval edges. With a crossing 75% along,
the original returned 25.0 where the answer is 75.0.

Also fixed: the reported frequency was the grid point `f[i]` rather than the
interpolated crossing `f_pos` that had just been computed and then discarded.

Interpolation now runs against `log10(f)` rather than `f`, since the frequency
grid is log-spaced.

---

## D4 — Unguarded index on the margin search

`indices(1)` with no emptiness check: a loop whose phase never crosses zero
raised, and the outer `try/catch` turned it into a generic error dialog. Both
margin functions now return `Margin(nan, nan)` with a `.found` property.

---

## D5 — Analog and digital OTA Type 3 disagreed

The analog path spread the second zero/pole pair by `√0.65`:

```text
wz2 = 2*pi*fc/sqrt(K*0.65);   wp3 = 2*pi*fc*sqrt(K*0.65)
```

while every other Type 3 path — including digital OTA — placed them coincident
with the first pair. Identical inputs produced two different transfer functions
depending on the Analog/Digital button. Now coincident everywhere.

If the 0.65 spread was a deliberate design choice rather than a slip, say so and
I will make it an explicit, exposed parameter applied consistently to both
paths instead of silently to one.

---

## D6 — Empty string assigned to numeric fields

`app.PhaseMarginEditField_2.Value = ''` on a `NumericEditField`, in Own Measure
mode. The engine now returns `Margin(nan, nan)`; blanking the field is a GUI-layer
concern and will be handled there.

---

## D7 — Type 3 error message named Type 2

`'Type 2 cannott exceed 90 degree boost'` raised from the Type 3 branch, with the
typo. Messages now name the actual type and limit.

---

## D9 — Boost exactly at the limit was accepted (new)

Found while retuning a test fixture. The guard was `if (Boost > 90)`, so a boost
of *exactly* 90° passed — and `K = tan(45° + 45°) = tan(90°)` is singular.
The design then proceeds with `K ≈ 1.6e16`, producing a 1.5 megafarad capacitor
and a flat 25 dB "compensator" with no dynamics at all. No error, no warning.

This is easy to hit in practice: plant phase −120°, requested margin 60°,
LT/Qspice format gives exactly 90°.

The check is now `>=`. Worth noting that my own first test suite used precisely
this combination as a fixture and passed it, because the degenerate result still
satisfied the gain-at-`fc` assertion — the tests have been retuned and a
dedicated test now pins the singular case.

---

## D8 — MyTF tab (not fixed: no defect to fix)

The tab has spinners for Integrator, Pole, Zero, DC Gain, Fp0–Fp3 and K, and no
callbacks anywhere in the file. This is unimplemented functionality rather than
a bug, so there is nothing to port. Tell me what it was meant to do and I will
build it.

---

## Correction to SPEC.md

§9 described the gain-margin search as finding the first **upward** zero
crossing of the loop phase. Re-reading `semne = sign(0 - phase_OL)` with the
condition `semne(i) < 0 & semne(i+1) > 0`, this resolves to `ph[i] > 0` and
`ph[i+1] < 0` — a **downward** crossing, which is the correct behaviour for a
loop phase falling through zero. My description was wrong; the app was right.
SPEC.md §9 has been amended.

---

## E1 — Nyquist realisability warnings (enhancement, not in the original)

Neither the original nor the first cut of the port checked whether the sample
rate could actually honour the design. It is easy to produce a compensator whose
real pole sits above Nyquist: `fc = 10 kHz`, plant `-25 dB / -120 deg`, margin
45 deg, `Ts = 5 us` places `fp2` at **477 kHz** against a Nyquist of 100 kHz.
The original emitted the coefficients with no comment.

`design()` now returns `DesignResult.warnings` and a `.realisable` property, and
also emits through the `warnings` module (`CompensatorWarning`) unless
`emit_warnings=False`.

Two thresholds:

| Band | Severity | Meaning |
|---|---|---|
| `f >= fs/2` | CRITICAL | not realisable; response will not match the design |
| `fs/4 <= f < fs/2` | WARNING | usable, but Tustin warping is significant |

Rather than only flagging the problem, the message reports where the
singularity actually ends up. Tustin maps the whole s-plane into the unit
circle, so a pole above Nyquist is not lost — it is compressed:

```
f_realised = arctan(pi * f_c * Ts) / (pi * Ts)
```

which is the inverse of `Omega = (2/Ts)*tan(w*Ts/2)`. For the case above, the
477 kHz pole is realised at **91.6 kHz**, just under Nyquist — so the shipped
coefficients describe a meaningfully different compensator from the one on the
Bode plot.

`fp0` is excluded from the check: it is the integrator's gain constant, not a
singularity location.

---

## Summary

| ID | Area | Severity | Status |
|---|---|---|---|
| D1a | OTA Type 3 `R2` | high — 15.5% gain error | fixed |
| D1b | OTA Type 3 `C2` | high — pole 33% low | fixed |
| D1c | OTA Type 3 `C3` | high — zero 25% low | fixed |
| D2 | delay phase vs frequency | medium — plot only | fixed |
| D3 | gain-margin weights | medium | fixed |
| D4 | unguarded index | medium — crash | fixed |
| D5 | analog/digital OTA T3 mismatch | medium | fixed, confirm intent |
| D6 | `''` to numeric field | low | fixed |
| D7 | wrong type in message | cosmetic | fixed |
| D9 | singular boost accepted | high — silent nonsense | fixed |
| D8 | MyTF inert | n/a | needs your input |
| E1 | Nyquist realisability | enhancement | added |
