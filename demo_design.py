"""
demo_design.py -- runnable example of the compensator engine.

    python demo_design.py

No GUI yet; this prints what the Compensator / OpenLoop tabs would show.
Edit the INPUTS block to try your own numbers.
"""

import numpy as np

from compensator_core import (
    CompType, Domain, ErrorAmp, PhaseFormat,
    Severity, compensator_response, design, gain_margin, nyquist_limit,
    open_loop, phase_margin,
)

# ------------------------------------------------------------------ INPUTS
# These mirror the Auto Placement tab, but in SI units (the GUI's kHz / us /
# kohm / mA/V scaling is a presentation concern and lives in the GUI layer).

fc            = 10e3        # Cutoff Frequency        [Hz]   (GUI: kHz)
plant_gain_db = -25.0       # Plant Gain at fc        [dB]
plant_phase   = -120.0      # Plant Phase at fc       [deg]
phase_margin_ = 45.0        # Phase Margin target     [deg]

amp           = ErrorAmp.OPAMP
ctype         = CompType.TYPE2
domain        = Domain.ANALOG
phase_format  = PhaseFormat.LT_QSPICE

R1            = 10e3        # [ohm]  (GUI: kohm)
Rb            = 5e3         # [ohm]
gm            = 2e-3        # [S]    (GUI: mA/V), OTA only
Ts            = 5e-6        # [s]    (GUI: us),   Digital only
T_delay       = 1e-6        # [s]    (GUI: us),   Digital only
include_gdiv  = False
# --------------------------------------------------------------------------


def banner(text):
    print(f"\n{text}\n" + "-" * len(text))


def run(domain):
    res = design(fc, plant_gain_db, plant_phase, phase_margin_,
                 amp, ctype, domain, phase_format,
                 R1=R1, Rb=Rb, gm=gm, Ts=Ts, T_delay=T_delay,
                 include_gdiv=include_gdiv, emit_warnings=False)

    banner(f"{domain.value} {ctype.value} {amp.value}")
    print(f"  required boost   {res.boost_deg:8.3f} deg")
    print(f"  k-factor K       {res.K:8.4f}")
    if domain is Domain.DIGITAL:
        print(f"  phase loss @ fc  {res.phase_loss_deg:8.3f} deg")
    if res.Gdiv is not None:
        print(f"  Gdiv             {res.Gdiv:8.4f}")

    print("\n  singularities [Hz]")
    for k, v in res.pz.as_hz().items():
        print(f"    {k:<5} {v:14.4f}")

    if res.warnings:
        print("\n  realisability")
        for w in res.warnings:
            mark = "!!" if w.severity is Severity.CRITICAL else " *"
            print(f"   {mark} {w.message}")
        if domain is Domain.DIGITAL:
            print(f"      Nyquist = {nyquist_limit(Ts) / 1e3:.3f} kHz")

    if res.components is not None:
        print("\n  components [SI]")
        for line in res.components.formatted():
            print(f"    {line}")

    if res.discrete is not None:
        print("\n  coefficients")
        for line in res.discrete.as_defines(pad_to=4):
            print(f"    {line}")

    # ---- open loop, assuming a flat plant (replace with imported sweep data)
    f_top = fc * 100
    if domain is Domain.DIGITAL:
        f_top = min(f_top, nyquist_limit(Ts))     # above Nyquist is aliased
    f = np.logspace(np.log10(fc / 100), np.log10(f_top), 20001)
    cg, cp = compensator_response(res, f, domain)
    g_ol, p_ol = open_loop(f, np.full_like(f, plant_gain_db),
                           np.full_like(f, plant_phase), cg, cp,
                           domain, phase_format,
                           Ts=Ts, T_delay=T_delay, fc=fc)

    pm = phase_margin(f, g_ol, p_ol, domain=domain, Ts=Ts)
    gmg = gain_margin(f, g_ol, p_ol, domain=domain, Ts=Ts)
    print("\n  margins")
    print(f"    phase margin  {pm.value:8.3f} deg at {pm.frequency:12.2f} Hz"
          if pm.found else "    phase margin  none (no 0 dB crossing)")
    print(f"    gain margin   {gmg.value:8.3f} dB  at {gmg.frequency:12.2f} Hz"
          if gmg.found else "    gain margin   none (no phase crossing)")


if __name__ == "__main__":
    run(Domain.ANALOG)
    run(Domain.DIGITAL)
    banner("note")
    print("  The plant here is flat at the stated gain/phase, which is the")
    print("  'Own Measure' case. 'Auto Measure' needs the file importer,")
    print("  which is still blocked on a sample LTspice/QSpice CSV.")
