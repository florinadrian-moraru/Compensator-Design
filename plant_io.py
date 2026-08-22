"""
plant_io.py -- plant frequency-response import.

The original used a fixed `textscan` format string and would fail on anything
that did not match exactly. Simulator exports vary a lot in delimiter, header,
and number formatting, so this reader sniffs the layout instead and reports
what it found. Handles the formats the original expected plus the common
variants, including LTspice's parenthesised "(-12.3dB,-45.6deg)" style.

Returns a PlantData with the raw sweep and, per the original's rule, a
pchip-interpolated 15000-point log grid when the source has fewer than 8000
points.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass

import numpy as np
from scipy.interpolate import PchipInterpolator

from compensator_core import FileFormat, PhaseFormat, interp_log

RESAMPLE_BELOW = 8000       # original threshold
RESAMPLE_POINTS = 15000     # original target
MIN_POINTS = 10             # original validity floor

# "(-12.345dB,-45.6°)"  /  "(-12.345dB,-45.6deg)"
_DB_DEG = re.compile(
    r"\(\s*([-+0-9.eE]+)\s*dB\s*,\s*([-+0-9.eE]+)\s*(?:°|deg)?\s*\)",
    re.IGNORECASE)
# "(1.234e-3,-5.6e-2)" -- cartesian complex in parentheses
_CARTESIAN = re.compile(r"\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)")
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


class PlantImportError(ValueError):
    """Raised when a file cannot be interpreted as a frequency response."""


def sniff(path) -> str:
    """Identify the container from magic bytes, ignoring the extension.

    Measurement tools often export a workbook and name it .csv, and a text
    parser turned loose on ZIP bytes will happily scrape digits out of the
    compressed stream and return convincing nonsense. Check the bytes.
    """
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head[:4] == b"PK\x03\x04":
        return "zip"
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"          # legacy OLE2 workbook
    if b"\x00" in head:
        return "binary"
    return "text"


def _read_workbook(path):
    """Rows and a format hint from an .xlsx-style workbook.

    Columns that are entirely blank are dropped -- exports frequently carry a
    spacer column between frequency and the traces.
    """
    try:
        import openpyxl
    except ImportError as exc:                      # pragma: no cover
        raise PlantImportError(
            "This file is an Excel workbook (despite its extension). "
            "Install openpyxl to read it:  pip install openpyxl") from exc

    with zipfile.ZipFile(path) as z:
        if not any(n.startswith("xl/") for n in z.namelist()):
            raise PlantImportError(
                "File is a ZIP archive but not an Excel workbook.")

    # openpyxl validates by file extension, and this file is named .csv, so
    # hand it the bytes instead of the path.
    import io
    with open(path, "rb") as fh:
        buf = io.BytesIO(fh.read())
    wb = openpyxl.load_workbook(buf, data_only=True, read_only=True)
    ws = wb[wb.sheetnames[0]]

    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    if not rows:
        raise PlantImportError("Workbook is empty.")

    header = " ".join(str(c).lower() for c in rows[0] if c is not None)
    n_cols = max(len(r) for r in rows)
    numeric = []
    for c in range(n_cols):
        vals = [r[c] for r in rows[1:] if c < len(r)]
        if sum(isinstance(v, (int, float)) for v in vals) >= max(5, len(vals) // 2):
            numeric.append(c)

    if len(numeric) < 3:
        raise PlantImportError(
            f"Sheet '{ws.title}' has {len(numeric)} numeric column(s); "
            f"three are needed (frequency plus two traces).")

    ci, ca, cb = numeric[:3]
    out = []
    for r in rows[1:]:
        try:
            f, a, b = r[ci], r[ca], r[cb]
        except IndexError:
            continue
        if all(isinstance(v, (int, float)) for v in (f, a, b)):
            out.append((float(f), float(a), float(b)))

    hint = None
    if "db" in header and "phase" in header:
        hint = "gainphase"
    elif ("real" in header or "re(" in header) and \
         ("imag" in header or "im(" in header):
        hint = "complex"
    dropped = n_cols - len(numeric)
    return out, hint, ws.title, dropped


@dataclass
class PlantData:
    frequency: np.ndarray       # Hz, as read
    gain_db: np.ndarray
    phase_deg: np.ndarray
    f_grid: np.ndarray          # analysis grid (resampled or original)
    gain_grid: np.ndarray
    phase_grid: np.ndarray
    detected: str               # human-readable description of what was parsed
    resampled: bool
    notes: list
    file_format: FileFormat = None
    phase_format: PhaseFormat = None
    layout_reason: str = ""
    phase_reason: str = ""
    phase_confident: bool = True

    @property
    def n_points(self) -> int:
        return self.frequency.size

    def at(self, f: float) -> tuple[float, float]:
        """Gain [dB] and phase [deg] at exactly `f`, interpolated.

        Previously this snapped to the nearest grid point. On a resampled
        15000-point grid the error is small, but a raw sweep kept at its own
        spacing (over 8000 points, so no resampling) can be coarse near the
        chosen crossover, and the design is only as good as the plant values
        it starts from.
        """
        return (interp_log(self.f_grid, self.gain_grid, f),
                interp_log(self.f_grid, self.phase_grid, f))


_PAIR_LAYOUT = re.compile(r"^\s*[-+0-9.eE]+\s*[\t;| ]\s*[-+0-9.eE]+\s*,\s*[-+0-9.eE]+\s*$")
_TRIPLE_CSV = re.compile(r"^\s*[-+0-9.eE]+\s*,\s*[-+0-9.eE]+\s*,\s*[-+0-9.eE]+\s*$")


def detect_layout(path) -> tuple:
    """Guess the column layout without asking the user.

    Returns (FileFormat, reason). Signals, strongest first:
      1. explicit dB/degree markers in the data          -> gain/phase
      2. parenthesised (a,b) pairs                       -> complex
      3. structural: 'f <TAB> re,im' (different separator
         before and inside the pair) is the SPICE export -> complex
      4. all-comma triples with a dB/phase-ish header     -> gain/phase
      5. value-range fallback
    """
    kind = sniff(path)
    if kind == "zip":
        _, hint, _, _ = _read_workbook(path)
        if hint == "gainphase":
            return FileFormat.FREQ_GAIN_PHASE, "workbook headers name dB and phase"
        if hint == "complex":
            return FileFormat.FREQ_COMPLEX, "workbook headers name real and imaginary"
        return FileFormat.FREQ_GAIN_PHASE, "workbook, assumed gain/phase"

    header, pair_like, triple_like, rows = "", 0, 0, []
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        for i, line in enumerate(fh):
            if not line.strip():
                continue
            if i == 0 and not _NUMBER.match(line.strip()):
                header = line.lower()
                continue
            if _DB_DEG.search(line):
                return (FileFormat.FREQ_GAIN_PHASE,
                        "values carry explicit dB and degree markers")
            if _CARTESIAN.search(line):
                return FileFormat.FREQ_COMPLEX, "values are parenthesised (re, im) pairs"
            t = line.rstrip("\r\n")
            if _PAIR_LAYOUT.match(t):
                pair_like += 1
            elif _TRIPLE_CSV.match(t):
                triple_like += 1
            nums = _NUMBER.findall(t)
            if len(nums) >= 3:
                rows.append([float(x) for x in nums[:3]])
            if len(rows) > 400:
                break

    if pair_like > triple_like and pair_like > 5:
        return (FileFormat.FREQ_COMPLEX,
                "layout is 'frequency <tab> re,im', the SPICE complex export")
    if any(k in header for k in ("db", "magnitude", "phase", "deg")):
        return FileFormat.FREQ_GAIN_PHASE, "header names magnitude/phase"
    if any(k in header for k in ("real", "imag", "re(", "im(")):
        return FileFormat.FREQ_COMPLEX, "header names real/imaginary"

    if rows:
        a = np.asarray(rows, float)
        col3 = a[:, 2]
        # Degrees routinely exceed +/-180 after unwrapping; an imaginary part
        # that large alongside a small real part would be unusual.
        if np.max(np.abs(col3)) > 200 and np.max(np.abs(a[:, 1])) < 200:
            return (FileFormat.FREQ_GAIN_PHASE,
                    "column 3 spans more than +/-200, consistent with degrees")
    return (FileFormat.FREQ_COMPLEX,
            "no decisive marker; defaulted to complex (the SPICE export)")


def detect_phase_convention(f, gain_db, phase_deg) -> tuple:
    """Decide whether the plant phase needs the k-factor's -90 deg term.

    The two settings in the original differ by exactly 90 deg: one subtracts
    90 (the compensator integrator's own lag), the other does not -- it
    assumes the exported curve already carries +90 deg relative to a raw
    plant transfer function.

    Rather than read the low-frequency asymptote (which fails whenever the
    sweep starts past the first pole, as a 120-point SEPIC sweep does), use
    Bode's gain-slope/phase relation: for a minimum-phase system the phase is
    about 90 deg per 20 dB/decade of gain slope. The measured phase minus that
    prediction lands near 0 for a raw transfer function and near +90 for a
    pre-offset one, wherever in the band the sweep happens to start.

    Returns (PhaseFormat, reason, confident).
    """
    f = np.asarray(f, float)
    gain_db = np.asarray(gain_db, float)
    phase_deg = np.asarray(phase_deg, float)

    # Lowest half-decade, widened until the fit has enough points. A sparse
    # sweep can be octave-spaced at the bottom, giving only two samples in
    # half a decade.
    mask = f <= f[0] * 10 ** 0.5
    span = 0.5
    while mask.sum() < 5 and span < 1.5:
        span += 0.25
        mask = f <= f[0] * 10 ** span
    if mask.sum() < 3:
        mask = np.zeros_like(f, dtype=bool)
        mask[:min(5, f.size)] = True

    slope = float(np.polyfit(np.log10(f[mask]), gain_db[mask], 1)[0])
    predicted = 90.0 * slope / 20.0
    actual = float(np.median(phase_deg[mask]))
    dev = (actual - predicted + 180.0) % 360.0 - 180.0

    band = 35.0                            # leaves genuine gaps between buckets
    if abs(dev) <= band:
        return (PhaseFormat.LT_QSPICE,
                f"gain slope {slope:+.1f} dB/dec implies {predicted:+.0f} deg "
                f"and the file reads {actual:+.0f} deg, a raw plant transfer "
                f"function", True)
    if abs(abs(dev) - 180.0) <= band:
        return (PhaseFormat.LT_QSPICE,
                f"phase sits {dev:+.0f} deg from the minimum-phase estimate, "
                f"an inverting plant transfer function", True)
    if abs(dev - 90.0) <= band or abs(dev + 270.0) <= band:
        return (PhaseFormat.BODE100,
                f"phase runs {dev:+.0f} deg above the minimum-phase estimate, "
                f"i.e. already offset by +90 deg", True)
    return (PhaseFormat.LT_QSPICE,
            f"phase sits {dev:+.0f} deg from the minimum-phase estimate, "
            f"matching neither convention cleanly; assumed a raw plant "
            f"transfer function", False)


def _parse_line(line: str, fmt: FileFormat):
    """Return (f, a, b) or None if the line carries no usable data."""
    m = _DB_DEG.search(line)
    if m:
        head = _NUMBER.search(line[:m.start()])
        if head:
            return float(head.group()), float(m.group(1)), float(m.group(2)), "dbdeg"

    m = _CARTESIAN.search(line)
    if m:
        head = _NUMBER.search(line[:m.start()])
        if head:
            return float(head.group()), float(m.group(1)), float(m.group(2)), "pair"

    nums = _NUMBER.findall(line)
    if len(nums) >= 3:
        return float(nums[0]), float(nums[1]), float(nums[2]), "pair"
    return None


def read_plant(path, fmt: FileFormat = None) -> PlantData:
    """Read a frequency-response export.

    `fmt` selects the interpretation of columns 2 and 3:
      FREQ_GAIN_PHASE -> gain [dB], phase [deg]
      FREQ_COMPLEX    -> real, imaginary (linear)
    A parenthesised dB/deg field overrides `fmt`, since its meaning is explicit
    in the file and a mismatch is almost certainly a wrong radio button.
    """
    notes = []
    auto = fmt is None
    layout_reason = "selected manually"
    if auto:
        fmt, layout_reason = detect_layout(path)
    kind = sniff(path)

    if kind in ("zip", "xls"):
        if kind == "xls":
            raise PlantImportError(
                "This is a legacy .xls workbook. Re-save it as .xlsx or .csv.")
        rows_raw, hint, sheet, dropped = _read_workbook(path)
        rows = rows_raw
        kinds = ["dbdeg"] * len(rows) if hint == "gainphase" else ["pair"] * len(rows)
        notes.append(
            f"File is an Excel workbook, not text, despite its extension. "
            f"Read sheet '{sheet}'"
            + (f", skipping {dropped} blank column(s)." if dropped else "."))
        if hint == "gainphase" and fmt is FileFormat.FREQ_COMPLEX:
            notes.append(
                "Column headers name dB and phase, but 'Freq ComplexData' "
                "was selected. Read as gain/phase.")
            fmt = FileFormat.FREQ_GAIN_PHASE
        elif hint == "complex" and fmt is FileFormat.FREQ_GAIN_PHASE:
            notes.append(
                "Column headers name real and imaginary parts, but 'Freq "
                "Gain Phase' was selected. Read as complex.")
            fmt = FileFormat.FREQ_COMPLEX
        kinds = ["pair"] * len(rows)
    elif kind == "binary":
        raise PlantImportError(
            "File appears to be binary, not a text export. Check that it is a "
            "CSV/TXT frequency sweep and not a spreadsheet or archive.")
    else:
        rows, kinds = [], []
        n_lines = 0
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                n_lines += 1
                parsed = _parse_line(line, fmt)
                if parsed is None:
                    continue
                f, a, b, k = parsed
                rows.append((f, a, b))
                kinds.append(k)
        # A handful of header lines is normal; mostly-unparsed is not.
        if n_lines and len(rows) < 0.5 * n_lines:
            raise PlantImportError(
                f"Only {len(rows)} of {n_lines} lines parsed as data. The "
                f"file is probably not a three-column frequency sweep, or "
                f"uses a decimal comma.")

    if len(rows) < MIN_POINTS:
        raise PlantImportError(
            f"Only {len(rows)} usable data rows found. Expected at least "
            f"{MIN_POINTS}. The file may be empty or in an unexpected format.")

    arr = np.asarray(rows, float)
    f, a, b = arr[:, 0], arr[:, 1], arr[:, 2]

    explicit_dbdeg = kinds.count("dbdeg") > len(kinds) / 2
    if explicit_dbdeg:
        gain_db, phase_deg = a, b
        detected = "frequency + (dB, degrees) in parentheses"
        if fmt is FileFormat.FREQ_COMPLEX:
            notes.append(
                "File contains explicit dB/degree fields, but 'Freq "
                "ComplexData' was selected. Read as dB/degrees.")
    elif fmt is FileFormat.FREQ_COMPLEX:
        data = a + 1j * b
        if np.any(np.abs(data) == 0.0):
            raise PlantImportError(
                "Complex data contains a zero magnitude, so gain in dB is "
                "undefined. Check the export settings.")
        gain_db = 20.0 * np.log10(np.abs(data))
        phase_deg = np.rad2deg(np.unwrap(np.angle(data)))
        detected = "frequency + linear complex (real, imaginary)"
        if np.max(np.abs(data)) > 1e3 and np.min(b) < -170:
            notes.append(
                "Column 3 spans a range typical of degrees, not an imaginary "
                "part. If the plot looks wrong, try 'Freq Gain Phase'.")
    else:
        gain_db, phase_deg = a, np.rad2deg(np.unwrap(np.deg2rad(b)))
        detected = "frequency + gain [dB] + phase [degrees]"
        if np.max(np.abs(a)) > 300:
            notes.append(
                "Column 2 exceeds +/-300 dB, which is unusual. If the plot "
                "looks wrong, try 'Freq ComplexData'.")

    if phase_deg.size > 2:
        step = np.abs(np.diff(phase_deg))
        if np.any(step > 120.0):
            k = int(np.argmax(step))
            notes.append(
                f"Largest phase step is {step[k]:.0f} deg near "
                f"{f[k]:.4g} Hz, which unwrapping did not remove. Likely "
                f"measurement noise near the noise floor; check the top of "
                f"the sweep before trusting margins there.")

    order = np.argsort(f)
    if not np.array_equal(order, np.arange(f.size)):
        f, gain_db, phase_deg = f[order], gain_db[order], phase_deg[order]
        notes.append("Rows were not in ascending frequency order; sorted.")

    keep = f > 0
    if not keep.all():
        notes.append(f"Dropped {int((~keep).sum())} row(s) with f <= 0.")
        f, gain_db, phase_deg = f[keep], gain_db[keep], phase_deg[keep]

    f, idx = np.unique(f, return_index=True)
    gain_db, phase_deg = gain_db[idx], phase_deg[idx]

    resampled = f.size < RESAMPLE_BELOW
    if resampled:
        grid = np.logspace(np.log10(f[0]), np.log10(f[-1]), RESAMPLE_POINTS)
        gain_grid = PchipInterpolator(f, gain_db)(grid)
        phase_grid = PchipInterpolator(f, phase_deg)(grid)
        notes.append(
            f"{f.size} points resampled to {RESAMPLE_POINTS} on a log grid "
            f"(pchip), matching the original's behaviour below "
            f"{RESAMPLE_BELOW} points.")
    else:
        grid, gain_grid, phase_grid = f, gain_db, phase_deg

    pf, phase_reason, confident = detect_phase_convention(
        f, gain_db, phase_deg)
    if not confident:
        notes.append("Phase convention could not be determined confidently: "
                     + phase_reason)

    return PlantData(frequency=f, gain_db=gain_db, phase_deg=phase_deg,
                     f_grid=grid, gain_grid=gain_grid, phase_grid=phase_grid,
                     detected=detected, resampled=resampled, notes=notes,
                     file_format=fmt, phase_format=pf,
                     layout_reason=layout_reason, phase_reason=phase_reason,
                     phase_confident=confident)


def synthetic_grid(fc: float, decades: int = 2, n: int = 10000) -> np.ndarray:
    """Grid used in Own Measure mode: fc/100 .. fc*100, as the original."""
    return np.logspace(np.log10(fc / 10 ** decades),
                       np.log10(fc * 10 ** decades), n)
