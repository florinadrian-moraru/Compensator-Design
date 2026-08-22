# Compensator Design — Python port

Python port of `MyCompensator_V2`, a compensator design tool originally built
as a desktop app. No separate runtime, no licence.

## Run

```
pip install -r requirements.txt
python app_gui.py
```

Tests:

```
pytest -q                       # 158 tests
python demo_design.py           # headless worked example
```

## Desktop shortcut (Windows)

For everyday use you don't need a terminal at all — a double-clickable
desktop icon is included, launching `app_gui.py` with no console window.

1. **(Optional, recommended)** Double-click `setup_env.bat` once. It creates
   a dedicated `.venv` in this folder and installs everything from
   `requirements.txt` into it, so the app doesn't depend on whatever Python
   is on your system `PATH`. If you skip this step, the launcher falls back
   to the system `python`/`pythonw` on `PATH` — make sure the packages in
   `requirements.txt` are installed there instead.
2. Double-click **`Create Desktop Shortcut.bat`** once. It runs
   `create_shortcut.ps1` (via `powershell -ExecutionPolicy Bypass`, scoped to
   that one call only) to create a **"Compensator Design"** shortcut on your
   Desktop, pointing at `run_app.vbs` and using `icon.ico` as its icon.

From then on, double-clicking the desktop icon runs `app_gui.py` silently:

- `run_app.vbs` looks for `.venv\Scripts\pythonw.exe` first (created by
  `setup_env.bat`); if that's not there, it falls back to `pythonw.exe` on
  `PATH`.
- If Python can't be found at all, it shows a message box instead of doing
  nothing, so a broken setup is visible rather than silent.

`icon.ico` was generated from `splash_icon.png` (multi-resolution: 16–256 px).
Regenerate it from a new source image with Pillow if the icon ever changes:

```python
from PIL import Image
Image.open("splash_icon.png").convert("RGBA").save(
    "icon.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)]
)
```

You only need to redo step 2 (not step 1) if you move this folder to a new
location, since the shortcut's target and working directory are absolute
paths baked in at creation time.

## Files

| File | Role |
|---|---|
| `compensator_core.py` | design engine — k-factor, component synthesis, Tustin, margins, realisability. No GUI imports. |
| `plant_io.py` | plant sweep import (LTspice / QSpice / Bode 100 / FRA) |
| `mytf.py` | two-way transfer-function conversion for the MyTF tab |
| `units.py` | engineering-unit formatting and parsing |
| `app_gui.py` | PySide6 front end |
| `demo_design.py` | CLI example, no GUI needed |
| `test_core.py`, `test_mytf.py`, `test_units.py` | test suites (158 tests) |
| `images/` | reference schematics shown on the two right-hand tabs |
| `samples/` | real exports (QSpice, LTspice, APM) plus synthetic ones, used by the tests |
| `SPEC.md` | what the original application does, reverse-engineered |
| `CHANGELOG.md` | every defect found and how it was fixed |
| `requirements.txt` | runtime dependencies (PySide6, numpy, scipy, matplotlib, openpyxl) |
| `icon.ico`, `splash_icon.png` | desktop shortcut icon (built) and its source image |
| `run_app.vbs` | silent launcher used by the desktop shortcut |
| `setup_env.bat` | one-time: creates `.venv` and installs `requirements.txt` |
| `create_shortcut.ps1`, `Create Desktop Shortcut.bat` | one-time: creates the Desktop shortcut |

## Supported plant files

The reader sniffs the layout rather than assuming one:

| Layout | Example |
|---|---|
| `freq <TAB> re,im` | QSpice, LTspice cartesian export |
| `freq <TAB> (re,im)` | parenthesised cartesian |
| `freq <TAB> (-12.3dB,-45.6deg)` | LTspice dB/degree export |
| `freq, gain_dB, phase_deg` | Bode 100, FRA |
| `.xlsx` workbook | measured data saved from Excel, **even if named `.csv`** |

Blank spacer columns are skipped, descending sweeps are sorted, and a header
that explicitly names dB/phase or real/imaginary overrides the radio button.
Binary files and prose are rejected with a clear message rather than parsed
into nonsense.

## Validation switch

`strict_legacy=True` reproduces the original bit-for-bit, defects included, so
results can be diffed against the original application. Default is `False`
(corrected). See CHANGELOG.md.

## MyTF

Two-way transfer-function entry, either direction:

- **Coefficients → poles/zeros** — type N(s) and D(s) coefficients (descending
  powers of s); get pole and zero frequencies, with Q for conjugate pairs.
- **Poles/zeros → coefficients** — type frequencies (and Q where the root is a
  pair) plus the low-frequency gain and any integrators; get N(s) and D(s).

Either direction plots to the Compensator axes. Frequencies accept `2.5k`,
`2.5 kHz`, `1200`, `1.2 MHz`.

## Adaptive plot gridding

A resonance of quality Q is only `f0/Q` wide. At Q = 1e5 that is 1.6e-4 Hz,
while a 10000-point log grid over six decades steps 0.022 Hz — so a plain grid
walks straight over the peak and displays whichever sample landed nearest.
`adaptive_grid` adds points spaced geometrically in bandwidths around each
resonant pole or zero, which recovers the true peak (G·Q) to 0.01 dB. Real
poles and overdamped pairs are left alone; the window widens if a resonance
falls outside the requested decades.

## Units

Frequencies read as Hz / kHz / MHz / GHz, resistances as R / kR / MR
(schematic shorthand), capacitances as pF / nF / uF. Input fields accept the
same forms: `2.5k`, `2.5 kHz`, `1200`, `1.2 MHz`, and a decimal comma.

## Reference images

`images/` holds the two schematics shown on the right-hand tabs. Filenames are
matched loosely — anything in that folder whose name contains `analog` or
`digital` is used — and each tab has a browse button to point at a file
directly. If nothing loads, the tab lists what it actually found in the folder.

## Plot cursor

One cursor on every Bode pair: click to place, drag to move (the line thickens
and the pointer changes while held), right-click for max/min and *next* or
*previous* zero crossing — stepping wraps, so every crossing is reachable.
The frequency cell is editable and accepts engineering units. **Sync X axes** (on by default) keeps gain and phase on the same X limits when
you zoom or pan either one. **Auto Y** fits
the Y axes to whatever is inside the current X window; **Esc** leaves zoom or
pan mode; **Reset view** undoes all zoom and pan.

## Not yet done
- `strict_legacy()` context manager so one switch governs a whole calculation
- Save/load of designs, CSV export
- A true single-file `.exe` (PyInstaller); the Desktop shortcut above covers
  the same "double-click to launch" need without it for now
