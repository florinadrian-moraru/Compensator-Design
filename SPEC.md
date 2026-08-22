# MyCompensator V2 — Design Specification

Reverse-engineered from the original `MyCompensator_V2_29_10_2024_13_13`
desktop application (~3,759 lines of source). This document is the contract
for the Python port: everything the application computes, stated in a form
that can be verified independently of the original.

The original application's package is a ZIP-based bundle. Its internal
`document.xml` holds the complete class source; a bundled screenshot holds a
render of the running GUI. Both were recovered intact, so layout and logic are
known exactly.

Label in the GUI footer reads **v1.9** although the filename says V2.

---

## 1. Window layout

Two side-by-side tab groups in a single figure.

**Left — input (`TabGroup3`)**

| Tab | Purpose | Status |
|---|---|---|
| Auto Placement | k-factor design | complete |
| Manual Placement | direct pole/zero or direct component entry | complete |
| MyTF | spinners for Integrator / Pole / Zero / DC Gain / Fp0–Fp3 / K | **stub — controls exist, no callbacks, no logic** |

**Right — output (`TabGroup`)**

| Tab | Contents |
|---|---|
| Plant | plant gain + phase Bode; readouts `Gain at Fc`, `Phase at Fc` |
| Compensator | compensator gain + phase Bode; readouts `Gain`, `Boost at Fc`; text area with component values or `#define` block |
| OpenLoop | loop gain + phase Bode; readouts `Phase Margin @ f`, `Gain Margin @ f` |
| Analog Type2&Type3 | schematic reference image |
| Digital Type2&Type3 | schematic reference image |

The `Boost at Fc` / `Gain at Fc` labels are relabelled to `Max Boost` / `Gain`
when the Manual Placement tab is selected.

### 1.1 Auto Placement controls

```
Input type      : ( ) Own Measure      ( ) Auto Measure
  Plant Gain    [____] dB        (enabled for Own Measure)
  Plant Phase   [____] °         (enabled for Own Measure)
Plant Input Format:
  ( ) LT/Qspice Phase   ( ) Bode100 Phase
  ( ) Freq ComplexData  ( ) Freq Gain Phase   (enabled for Auto Measure)
  Path [____________]  [Select File]  (o)   <- lamp: red=no data, green=loaded
Type of Error amplifier:
  ( ) Opamp    ( ) OTA
  ( ) Type 2   ( ) Type 3
  ( ) Digital  ( ) Analog
  [ ] Include Gdiv in the coefficients.
  Cutoff Frequency [____] kHz
  Phase Margin     [____] °
  Sampling Period  [____] us      (Digital only)
  Time Delay       [____] us      (Digital only)
  R1               [____] kΩ
  Rb               [____] kΩ
  Transconductance [____] mA/V    (OTA only)
  [ Calculate compensator ]
```

### 1.2 Enable/disable rules (`startupFcn` + the `ButtonGroup_*` handlers)

- Own Measure → file controls off, Plant Gain/Phase on, lamp off.
- Auto Measure → file controls on, Plant Gain/Phase become read-back fields.
- Opamp → Transconductance off.
- Digital → R1 off; Rb off unless *Include Gdiv* is ticked.
- Analog → Sampling Period and Time Delay off.
- Type 2 → Fz2, Fp3, C3, R3 off (Manual tab).
- Manual tab, Opamp → Rb, Gm off.
- Manual tab, `Standard Components` unticked → C1, C2, R2, C3, R3 off
  (values are *derived* from the pole/zero spinners instead of entered).

---

## 2. Units

The GUI works in engineering units and scales on entry. The engine is SI.

| Field | GUI unit | Scale to SI |
|---|---|---|
| Cutoff Frequency | kHz | ×10³ |
| Sampling Period, Time Delay | µs | ×10⁻⁶ |
| R1, Rb, R2, R3 | kΩ | ×10³ |
| Transconductance / Gm | mA/V | ×10⁻³ |
| C1, C2, C3 (Manual tab) | nF | ×10⁻⁹ |
| Fz1, Fp0, Fp2, Fz2, Fp3 spinners | Hz | ×1 |

---

## 3. Data flow

```
plant data ──> G_from_Plant [dB], P_at_fc [°]  at f = fc
                     │
                     ├─ G_fc = 10^(−G_from_Plant/20)      (linear gain needed)
                     └─ Boost = f(PM, P_at_fc, format, domain)
                                    │
                              K = k-factor(Boost, type)
                                    │
                     ┌──────────────┴──────────────┐
              pole/zero set                  component values
                     │                              │
          H(s) or H(z) via Tustin          text area (R,C or #define)
                     │
        gain_reg [dB], phase_reg [°]  over the frequency grid
                     │
        loop = plant + compensator ──> PM, GM
```

**Own Measure** knows the plant at a single point only, so the frequency grid is
synthesised as `logspace(log10(fc/100), log10(fc*100), 10000)` and the OpenLoop
tab is left blank. **Auto Measure** uses the imported sweep grid and fills in the
OpenLoop tab.

---

## 4. Phase conventions — the critical detail

`G_fc = 10^(−G_plant_dB/20)` is the linear gain the compensator must supply at
`fc` so the loop crosses 0 dB there.

Required boost:

| Domain | Format | Boost |
|---|---|---|
| Analog | LT/Qspice | `PM − P_plant − 90` |
| Analog | Bode100 | `PM − P_plant` |
| Digital | LT/Qspice | `P_loss + PM − P_plant − 90` |
| Digital | Bode100 | `P_loss + PM − P_plant` |

with

```
P_loss = 360·fc·(Ts/2) + 360·fc·k·Ts ,  k = T_delay/Ts
       = 180·fc·Ts + 360·fc·T_delay          [degrees]
```

The two formats differ by exactly 90°. The `−90` in the LT/Qspice branch is the
standard k-factor term that accounts for the compensator's own integrator pole;
selecting *Bode100 Phase* suppresses it, which implies Bode 100 exports are
expected to already carry that offset. **This is the single assumption in the
port I would most like to confirm against a real measurement file** — see §11.

Guard rails: Type 2 rejects Boost > 90°, Type 3 rejects Boost > 180°, both
reject Boost < 0, with an error dialog. (The Type 3 message string incorrectly
says "Type 2 cannott exceed 90 degree" — cosmetic.)

Open-loop phase for plotting:

| Domain | Format | phase_OL |
|---|---|---|
| Analog | LT/Qspice | `P_plant + P_comp + 180` |
| Analog | Bode100 | `P_plant + P_comp + 90` |
| Digital | LT/Qspice | `P_plant + P_comp − P_loss + 180` |
| Digital | Bode100 | `P_plant + P_comp − P_loss + 90` |

`gain_OL = G_plant + G_comp` in all cases.

---

## 5. k-factor

```
Type 2:  K = tan(Boost/2 + 45°)
Type 3:  K = [tan(Boost/4 + 45°)]²
```

Placement (rad/s), identical for every Type 2 path and for every Type 3 path
except analog OTA (see §6.3):

```
Type 2:  wp0 = 2π·fc·G_fc/K      wz1 = 2π·fc/K       wp2 = 2π·fc·K
Type 3:  wp0 = 2π·fc·G_fc/K      wz1 = wz2 = 2π·fc/√K
                                 wp2 = wp3 = 2π·fc·√K
```

```
H(s) = (wp0/s) · Π(1 + s/wz_i) / Π(1 + s/wp_j)
```

**Verified property:** the analog paths compute component values first and then
derive the singularities from them, while the digital paths place the
singularities directly. These two routes are algebraically identical — proven
to 1e-12 relative in `test_core.py`. That equivalence is the port's strongest
internal check, and it holds for Opamp Type 2, Opamp Type 3, and OTA Type 2.

---

## 6. Component synthesis

### 6.1 Opamp Type 2 (R1 given)
```
C2 = 1/(2π·fc·G_fc·K·R1)      C1 = C2·(K²−1)      R2 = K/(2π·fc·C1)
wz1 = 1/(R2·C1)   wp0 = 1/(R1(C1+C2))   wp2 = (C1+C2)/(R2·C1·C2)
```

### 6.2 Opamp Type 3 (R1 given)
```
C2 = 1/(2π·fc·G_fc·R1)        C1 = C2·(K−1)       R2 = √K/(2π·fc·C1)
R3 = R1/(K−1)                 C3 = 1/(2π·fc·√K·R3)
wz1 = 1/(R2·C1)   wz2 = 1/(C3(R1+R3))   wp0 = 1/(R1(C1+C2))
wp2 = (C1+C2)/(R2·C1·C2)      wp3 = 1/(R3·C3)
```

### 6.3 OTA Type 2 (R1, Rb, gm given)
```
fp = K·fc     fz = fc/K
R2 = fp·G_fc·(R1+Rb) / [(fp−fz)·Rb·gm]
C1 = 1/(2π·R2·fz)             C2 = C1/(2π·R2·fp·C1 − 1)
wp0 = (Rb·gm)/((R1+Rb)(C1+C2))
```

### 6.4 OTA Type 3 — **contains defects, see §10**
```
K  = [tan(Boost/4+45°)]²
wz1 = 2π·fc/√K        wp2 = 2π·fc·√K
wz2 = 2π·fc/√(0.65K)  wp3 = 2π·fc·√(0.65K)      <- 0.65 spread, unique to this path
R2 = G_fc/gm/(Rb/(Rb+R1))
C1 = 1/(2π·fz1·R2)
C2 = C1/(2π·fp2·C1 + 1)                          <- DEFECT
C3 = 1/(2π·fz2·R1)
R3 = 1/(2π·fp3·C3)
```

The Manual Placement tab explicitly refuses OTA Type 3 with
`warning('OTA Type3 are not Implemented')`.

---

## 7. Discretisation and coefficient export

`c2d(H, Ts, 'tustin')` — plain bilinear, no prewarping. `scipy.signal.
cont2discrete(..., method='bilinear')` is exact-equivalent.

The denominator is then **negated** before export:

```
Denominator = H_d.Denominator * (−1)
A1 = Denominator(2)   A2 = Denominator(3)   A3 = Denominator(4)
```

so the emitted difference equation is

```
y[n] = B0·x[n] + B1·x[n−1] + B2·x[n−2] + B3·x[n−3]
              + A1·y[n−1] + A2·y[n−2] + A3·y[n−3]
```

with the A terms **added**, not subtracted. Type 2 emits `B3 = A3 = 0.0`.
Printed at 15 decimal places as a `#define` block.

If *Include Gdiv in the coefficients* is ticked, the numerator is divided by
`Gdiv = Rb/(R1+Rb)` — folding the feedback divider into the controller gain so
the firmware can work in raw ADC counts.

Compensator response in the digital case is evaluated on the unit circle,
`z = exp(j·2π·f·Ts)`, not from the continuous prototype.

---

## 8. Plant import

One header line is read and discarded. Then:

**Freq Gain Phase** (Bode 100, FRA): three columns — `f [Hz]`, `gain [dB]`,
`phase [deg]` — used directly.

**Freq ComplexData** (LTspice / QSpice): `textscan` format string `'%f%f,%f'`,
i.e. frequency, then real and imaginary parts separated by a comma. Converted
as `data = re + j·im`, then `gain = 20·log10|data|`, `phase = unwrap(∠data)`.

> The data must therefore be **linear Cartesian**, not dB/degrees. An LTspice
> export left in its default `(-12.3dB,-45.6°)` form will not parse, and if it
> did parse it would be interpreted wrongly. Worth a validity check in the port.

**Resampling:** if fewer than 8000 points, the sweep is interpolated onto
`logspace(log10(f_min), log10(f_max), 15000)` using `pchip`. Otherwise the
original grid is kept. `scipy.interpolate.PchipInterpolator` matches the
original's `pchip` interpolation behaviour.

Validity: fewer than 10 points → error dialog, lamp red, axes cleared.

---

## 9. Margins (Auto Measure only)

**Phase margin** — index of minimum `|gain_OL|`, phase read at that index.
No interpolation; resolution is one grid point.

**Gain margin** — first **downward** zero crossing of `phase_OL` (the loop
phase falling through zero), then linear interpolation in *linear* frequency:

```
f_pos   = (f[i+1]·ph[i] − f[i]·ph[i+1]) / (ph[i] − ph[i+1])
Pondere = |f[i] − f_pos| / |f[i] − f[i+1]|
GM      = gain[i]·Pondere + gain[i+1]·(1 − Pondere)
```

---

## 10. Defects and inconsistencies found

Ordered by how much they can bite.

**D1 — OTA Type 3 component values are wrong (silent).**
`C2 = C1/(2π·fp2·C1 + 1)` omits `R2` from the denominator and uses `+1` where
every sibling equation uses `−1`. Compare OTA Type 2:
`C2 = C1/(2π·R2·fp·C1 − 1)`. Numerically, for `fc=10 kHz, G_fc=25 dB, R1=10k,
Rb=5k, gm=2 mA/V, Boost=60°`, the shipped expression yields `C2 = 1.033 nF`
against the correct `0.517 nF` — a factor of 2 — which places the real pole at
72.6 krad/s instead of 108.8 krad/s, **33% low**. The Bode plot is unaffected
because it is built from the pole/zero set rather than the components, so the
plotted curve looks right while the values you would build are wrong.

**D2 — Constant delay phase subtracted at all frequencies.**
`P_loss` is a scalar evaluated at `fc`, yet `phase_OL` subtracts it across the
whole sweep. The true lag is frequency-proportional, `−360·f·(Ts/2 + T_delay)`.
Correct at `fc`, increasingly wrong away from it; the plotted phase margin
number is fine but the shape of the open-loop phase curve is not.

**D3 — Gain-margin interpolation weights are transposed.**
`GM = gain[i]·Pondere + gain[i+1]·(1−Pondere)` — `Pondere` is the normalised
distance *from* `f[i]`, so it should weight `gain[i+1]`. Undetectable when the
crossing falls mid-interval (the symmetric case), biased otherwise. Also
`atEditField_2` reports the grid point `f[i]` rather than the interpolated
`f_pos` that was just computed.

**D4 — Gain-margin search can throw.**
`indices(1)` with no emptiness guard; if `phase_OL` never crosses zero upward,
this raises and is swallowed by the outer `try/catch` into a generic dialog.

**D5 — Analog vs digital OTA Type 3 disagree.**
Analog spreads the second zero/pole pair by `√0.65`; digital places them
coincident. Same nominal design, two different transfer functions.

**D6 — Empty string assigned to numeric fields.**
In Own Measure mode, `app.PhaseMarginEditField_2.Value = ''` on a
`NumericEditField`. Likely raises and is caught silently.

**D7 — Type 3 error message names Type 2.** Cosmetic.

**D8 — MyTF tab is inert.** Controls laid out, never wired.

None of D1–D8 affect the Opamp Type 2 / Type 3 paths, which are the ones I
expect see the most use, and which I have verified as internally consistent.

---

## 11. Open questions

1. **Bode 100 phase offset.** §4 assumes the 90° difference between the two
   format buttons is a plant-export convention. One real Bode 100 CSV plus the
   corresponding LTspice export of the same plant would settle it.
2. **Freq ComplexData layout.** One genuine LTspice and one genuine QSpice
   export file, so the parser can be locked to the real delimiter and header.
3. **D1–D9: repaired.** All are fixed and live by default; `strict_legacy=True`
   restores the original behaviour for side-by-side validation. See CHANGELOG.md.
   The only one needing your confirmation is D5 (the `√0.65` spread) — was that
   deliberate?
4. **Schematic images** for the two reference tabs are not in the package
   (they live in the original application's binary UI model, not the code) —
   I need PNGs or I can redraw them.
5. **Default field values** likewise live in the original application's binary
   model file. A screenshot of the app with defaults loaded would capture them
   in one shot.

---

## 12. Port status

| Component | State |
|---|---|
| `compensator_core.py` | k-factor design, all four topologies, Tustin, coefficient export, response evaluation, open loop, margins — **done, 37 tests passing** |
| Plant file import | specified, not yet written (blocked on Q2) |
| Open loop + margins | **done**, interpolated, defects D2/D3/D4 fixed |
| Manual Placement engine | specified, not yet written |
| PySide6 GUI | not started |
| PyInstaller packaging | not started |
