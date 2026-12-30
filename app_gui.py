"""
app_gui.py -- PySide6 front end, laid out to mirror the original application.

Left tab group  : Auto Placement | Manual Placement | MyTF
Right tab group : Plant | Compensator | OpenLoop | Analog ref | Digital ref

Value fields are in base SI units (Hz, s, R/Ω, A/V, F) and accept typed
engineering-prefix shorthand where it makes sense (e.g. "2.5k", "10m",
"1.2 Meg") via EngSpinBox; displayed values are trimmed to at most a few
decimal places rather than Qt's fixed-width padding, see units.fmt_num.
All computation lives in compensator_core / plant_io -- this file only marshals
values and draws.
"""

from __future__ import annotations

import os
import re
import sys
import traceback

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as Canvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtGui import (QColor, QCursor, QFont, QKeySequence, QPainter,
                           QPixmap, QShortcut, QValidator)
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QComboBox, QMenu, QRadioButton, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from compensator_core import (
    CompType, Domain, ErrorAmp, FileFormat, PhaseFormat, PlantSource, PoleZero,
    Severity, TWO_PI, compensator_response, design, gain_margin, interp_log,
    manual_design, nyquist_limit, open_loop, phase_margin, step_crossing,
    zero_crossings,
)
from units import (
    fmt_eng, fmt_farad, fmt_hz, fmt_num, fmt_ohm, format_components,
    parse_eng, parse_hz, scale_for_display, HZ_PREFIXES,
    HZ_PREFIXES_NO_MILLI, OHM_PREFIXES, FARAD_PREFIXES, SECONDS_PREFIXES,
    SIEMENS_PREFIXES,
)
from mytf import (
    TF, Factor, TFError, describe, format_polynomial, from_coefficients,
    plot_grid, response, to_coefficients,
)
from plant_io import PlantImportError, read_plant, synthetic_grid

VERSION = "v2.0.1-py"


# --------------------------------------------------------------------------
# Small widgets
# --------------------------------------------------------------------------

class Lamp(QWidget):
    """The red/green status lamp from the original."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(18, 18)
        self._on = False

    def set_state(self, on: bool):
        self._on = on
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(80, 200, 100) if self._on else QColor(230, 110, 110))
        p.setPen(QColor(90, 90, 90))
        p.drawEllipse(2, 2, 14, 14)


class EngSpinBox(QDoubleSpinBox):
    """QDoubleSpinBox that displays values trimmed to at most
    `display_decimals` decimal places with no trailing zeros (25 shows as
    "25", 26.703 shows as "26.703"), and, when `prefixes` is given, accepts
    typed engineering-prefix shorthand (e.g. "2.5k", "10m", "1.2 Meg")
    which is converted to the field's base unit on commit.

    The spin box's own value is always in the base unit named by
    `unit_names` (e.g. Hz, s, R, F, A/V) -- prefixes are purely a typing
    convenience, not a redisplay format.
    """

    def __init__(self, prefixes=(), unit_names=(), display_decimals=3):
        super().__init__()
        self._prefixes = set(prefixes)
        self._unit_names = tuple(unit_names)
        self._display_decimals = display_decimals

    def textFromValue(self, value):
        if self._prefixes:
            scaled, pre = scale_for_display(value, self._prefixes)
            return fmt_num(scaled, self._display_decimals) + pre
        return fmt_num(value, self._display_decimals)

    def valueFromText(self, text):
        v = parse_eng(text, self._prefixes, self._unit_names)
        return self.minimum() if v is None else v

    def validate(self, text, pos):
        t = text.strip()
        if t in ("", "-", "+", "."):
            return (QValidator.Intermediate, text, pos)
        if parse_eng(t, self._prefixes, self._unit_names) is not None:
            return (QValidator.Acceptable, text, pos)
        # Still-being-typed text (e.g. "2." or "2.5" before the prefix
        # letter, or the prefix/unit letters themselves) stays editable
        # rather than being rejected outright.
        if re.match(r"^[-+]?[0-9]*\.?[0-9]*([eE][-+]?[0-9]*)?"
                    r"[a-zA-ZµΩ/]*$", t):
            return (QValidator.Intermediate, text, pos)
        return (QValidator.Invalid, text, pos)


def num(value=0.0, lo=-1e12, hi=1e12, dec=4, step=1.0,
        prefixes=(), unit_names=(), display_decimals=3):
    """Build a value spin box. `dec` is the box's *internal* precision
    (must be generous enough that the smallest accepted prefix, e.g. pico,
    doesn't get rounded away); `display_decimals` caps what's shown."""
    s = EngSpinBox(prefixes, unit_names, display_decimals)
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(value)
    s.setKeyboardTracking(False)
    # Small enough that a QFormLayout row can drop the label above the field
    # (see WrapLongRows below) and still let the whole panel shrink -- a
    # value field only ever needs to fit a handful of digits plus a prefix
    # letter, not a fixed 110px regardless of context.
    s.setMinimumWidth(70)
    return s


def readout():
    e = QLineEdit()
    e.setReadOnly(True)
    e.setMaximumWidth(120)
    e.setAlignment(Qt.AlignRight)
    return e


def radio_pair(a, b, checked_first=True, vertical=False):
    """`vertical=True` stacks the two buttons instead of placing them side
    by side -- for a long-label pair (e.g. "Coefficients -> poles/zeros"),
    side by side forces the whole panel to a wide minimum width; stacked,
    each button only needs its own width."""
    ra, rb = QRadioButton(a), QRadioButton(b)
    g = QButtonGroup()
    g.addButton(ra, 0)
    g.addButton(rb, 1)
    (ra if checked_first else rb).setChecked(True)
    row = QVBoxLayout() if vertical else QHBoxLayout()
    row.addWidget(ra)
    row.addWidget(rb)
    if not vertical:
        row.addStretch()
    return g, ra, rb, row


# A discrete compensator's Tustin numerator has an exact zero at z = -1,
# so the gain genuinely dives towards -inf at fs/2, 3*fs/2, 5*fs/2, ... In
# floating point this lands a bit short of -inf (typically -200 to -300 dB,
# not literal -inf) because of rounding in the polynomial evaluation, so it
# can't be filtered with np.isfinite alone. No real trace in this app -- a
# measured plant sweep or a compensator's normal passband -- ever legitimately
# reads this low, so anything at or below this floor is treated as one of
# these Nyquist-image nulls: excluded from Y autoscale and from "find
# min/max gain" (it would otherwise always "win"), but still plotted, so it
# draws as the deep notch it actually is rather than distorting the rest of
# the view.
_NULL_FLOOR_DB = -150.0


class BodePair(QWidget):
    """Stacked gain/phase axes, log frequency, with one draggable cursor.

    Cursor behaviour mirrors the DHO924S FRA tool: click to place, drag to
    move, right-click for Find Max / Find Min / Find Zero, and an editable
    readout table whose frequency cell snaps to the nearest sample. Yields to
    the navigation toolbar whenever pan or zoom is active.
    """

    def __init__(self, ylabel_top="Gain [dB]", ylabel_bot="Phase [degree]"):
        super().__init__()
        self.fig = Figure(figsize=(5, 5), layout="constrained")
        self.canvas = Canvas(self.fig)
        self.toolbar = NavigationToolbar(self.canvas, self)
        self.ax_g = self.fig.add_subplot(211)
        self.ax_p = self.fig.add_subplot(212)
        for ax, yl in ((self.ax_g, ylabel_top), (self.ax_p, ylabel_bot)):
            ax.set_xscale("log")
            ax.grid(True, which="both", alpha=0.35)
            ax.set_xlabel("Frequency [Hz]")
            ax.set_ylabel(yl)

        self.traces = {}          # name -> (f, gain, phase, color)
        self.cursor_f = None
        self._dragging = False
        self._vlines = []
        self._marks = []

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Trace", "Frequency [Hz]", "Gain [dB]", "Phase [\u00b0]"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        # Height tracks the actual row count (see _sync_table_height) instead
        # of a fixed cap -- with only a header and 1-3 trace rows, a fixed
        # 130px left a band of empty space below the last row; the freed
        # space now goes to the plot canvas, which has the stretch factor.
        self.table.setEditTriggers(QTableWidget.DoubleClicked
                                   | QTableWidget.EditKeyPressed)
        self.table.itemChanged.connect(self._on_table_edit)
        self._suppress_table = False
        self._sync_table_height()

        btn_auto = QPushButton("Auto Y")
        btn_auto.setMaximumWidth(80)
        btn_auto.setToolTip("Rescale both Y axes to the data currently "
                            "visible in X (Ctrl+Y)")
        btn_auto.clicked.connect(self.autoscale_y)
        btn_full = QPushButton("Reset view")
        btn_full.setMaximumWidth(90)
        btn_full.setToolTip("Undo all zoom and pan (Esc also leaves zoom mode)")
        btn_full.clicked.connect(self.reset_view)
        self.cb_syncx = QCheckBox("Sync X axes")
        self.cb_syncx.setChecked(True)
        self.cb_syncx.setToolTip(
            "Zooming or panning either plot applies the same X limits to the "
            "other, so gain and phase stay aligned")
        btn_clear = QPushButton("Clear cursor")
        btn_clear.setMaximumWidth(110)
        btn_clear.clicked.connect(self.clear_cursor)
        hint = QLabel("click to place \u2022 drag to move \u2022 right-click for "
                      "max/min/zero \u2022 edit the frequency cell to snap")
        hint.setStyleSheet("color:#777;")
        bar = QHBoxLayout()
        bar.addWidget(btn_auto)
        bar.addWidget(btn_full)
        bar.addWidget(self.cb_syncx)
        bar.addWidget(btn_clear)
        bar.addWidget(hint, 1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.toolbar)
        lay.addWidget(self.canvas, 1)
        lay.addLayout(bar)
        lay.addWidget(self.table)

        # Keep the two X axes together. A guard flag stops the two callbacks
        # from bouncing the limits back and forth.
        self._syncing = False
        self.ax_g.callbacks.connect("xlim_changed", self._mirror_xlim)
        self.ax_p.callbacks.connect("xlim_changed", self._mirror_xlim)

        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)

        # Matplotlib's toolbar has no key binding to leave zoom/pan, so the
        # button stays latched until it is clicked again. Wire Esc to it.
        self.canvas.setFocusPolicy(Qt.StrongFocus)
        for seq, slot in ((QKeySequence(Qt.Key_Escape), self.cancel_tool),
                          (QKeySequence("Ctrl+Y"), self.autoscale_y)):
            sc = QShortcut(seq, self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

    # ------------------------------------------------------------ view aids

    def _mirror_xlim(self, changed_ax):
        if self._syncing or not self.cb_syncx.isChecked():
            return
        other = self.ax_p if changed_ax is self.ax_g else self.ax_g
        lims = changed_ax.get_xlim()
        if other.get_xlim() == lims:
            return
        self._syncing = True
        try:
            other.set_xlim(lims, emit=False)
        finally:
            self._syncing = False
        self.canvas.draw_idle()

    def cancel_tool(self):
        """Leave whichever navigation tool is latched."""
        mode = self.toolbar.mode
        if mode == "zoom rect":
            self.toolbar.zoom()
        elif mode == "pan/zoom":
            self.toolbar.pan()
        self.canvas.setCursor(Qt.ArrowCursor)

    def autoscale_y(self):
        """Fit each Y axis to the data inside the current X window.

        A digital compensator's gain genuinely dives towards -inf at every
        odd multiple of Nyquist (see `_NULL_FLOOR_DB`); those points are
        excluded here so one periodic null doesn't flatten the rest of the
        curve against the top of the axis.
        """
        for ax, which in ((self.ax_g, 1), (self.ax_p, 2)):
            lo, hi = ax.get_xlim()
            vals = []
            for f, g, p, _ in self.traces.values():
                y = g if which == 1 else p
                m = (f >= lo) & (f <= hi)
                if m.any():
                    vals.append(y[m])
            if not vals:
                continue
            v = np.concatenate(vals)
            v = v[np.isfinite(v)]
            if which == 1:
                v = v[v > _NULL_FLOOR_DB]
            if v.size == 0:
                continue
            lo_y, hi_y = float(v.min()), float(v.max())
            pad = 0.05 * (hi_y - lo_y) if hi_y > lo_y else max(1.0, abs(hi_y))
            ax.set_ylim(lo_y - pad, hi_y + pad)
        self.canvas.draw_idle()

    def reset_view(self):
        self.cancel_tool()
        for ax in (self.ax_g, self.ax_p):
            ax.relim()
            ax.autoscale()
            ax.set_xscale("log")
        self.canvas.draw_idle()

    # ---------------------------------------------------------------- data

    def clear(self):
        for ax in (self.ax_g, self.ax_p):
            for line in list(ax.lines):
                line.remove()
            leg = ax.get_legend()
            if leg:
                leg.remove()
        self.traces.clear()
        self._vlines.clear()
        self._marks.clear()
        self._refresh_table()
        self.canvas.draw_idle()

    def plot(self, f, gain, phase, label=None, color=None, marker_f=None):
        name = label or f"trace {len(self.traces) + 1}"
        ln, = self.ax_g.plot(f, gain, label=name, color=color, lw=1.4)
        self.ax_p.plot(f, phase, label=name,
                       color=color if color else "tab:red", lw=1.4)
        self.traces[name] = (np.asarray(f, float), np.asarray(gain, float),
                             np.asarray(phase, float), ln.get_color())
        if marker_f:
            for ax in (self.ax_g, self.ax_p):
                ax.axvline(marker_f, color="0.5", ls="--", lw=0.9, zorder=1)
        for ax in (self.ax_g, self.ax_p):
            if label:
                ax.legend(loc="upper right", fontsize=8)
            ax.relim()
            ax.autoscale_view(scaley=False)   # X only here
        self.autoscale_y()                    # Y, ignoring Nyquist nulls
        if self.cursor_f is not None:
            self._draw_cursor()
        self.canvas.draw_idle()

    # -------------------------------------------------------------- cursor

    def set_cursor(self, f_hz):
        if not self.traces or f_hz is None or f_hz <= 0:
            return
        lo = min(f[0] for f, *_ in self.traces.values())
        hi = max(f[-1] for f, *_ in self.traces.values())
        self.cursor_f = float(np.clip(f_hz, lo, hi))
        self._draw_cursor()
        self._refresh_table()
        self.canvas.draw_idle()

    def clear_cursor(self):
        self.cursor_f = None
        self._remove_cursor_artists()
        self._refresh_table()
        self.canvas.draw_idle()

    def _remove_cursor_artists(self):
        for a in self._vlines + self._marks:
            try:
                a.remove()
            except ValueError:
                pass
        self._vlines, self._marks = [], []

    def _draw_cursor(self):
        self._remove_cursor_artists()
        if self.cursor_f is None:
            return
        for ax in (self.ax_g, self.ax_p):
            self._vlines.append(
                ax.axvline(self.cursor_f, color="#c8102e", lw=1.0, zorder=5))
        lw = 2.2 if self._dragging else 1.0
        col_line = "#ff3b30" if self._dragging else "#c8102e"
        for ln in self._vlines:
            ln.set_linewidth(lw)
            ln.set_color(col_line)
        for f, g, p, col in self.traces.values():
            gx = interp_log(f, g, self.cursor_f)
            px = interp_log(f, p, self.cursor_f)
            for ax, y in ((self.ax_g, gx), (self.ax_p, px)):
                m, = ax.plot([self.cursor_f], [y], "o",
                             ms=7 if self._dragging else 5, color=col,
                             mec=col_line, mew=1.2, zorder=6)
                self._marks.append(m)

    def _sample(self, name):
        """Values at the exact cursor frequency, interpolated in log(f).

        Not the nearest sample: the readout would then disagree with the
        frequency the user typed or dragged to, and on a coarse sweep the
        error is visible.
        """
        f, g, p, _ = self.traces[name]
        return (self.cursor_f,
                interp_log(f, g, self.cursor_f),
                interp_log(f, p, self.cursor_f))

    def _refresh_table(self):
        self._suppress_table = True
        self.table.setRowCount(len(self.traces))
        for r, name in enumerate(self.traces):
            vals = ["\u2014"] * 3
            if self.cursor_f is not None:
                fx, gx, px = self._sample(name)
                vals = [fmt_hz(fx), fmt_num(gx), fmt_num(px)]
            for c, txt in enumerate([name] + vals):
                it = QTableWidgetItem(txt)
                if c != 1:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()
        self._suppress_table = False
        self._sync_table_height()

    def _sync_table_height(self):
        """Fit the table to header + actual rows, no more -- so an empty or
        near-empty cursor table (the common case right after a calculation,
        before a cursor has been placed) doesn't reserve a fixed block of
        blank space that the plot canvas could otherwise use."""
        rows = self.table.rowCount()
        row_h = self.table.verticalHeader().defaultSectionSize()
        frame = 2 * self.table.frameWidth()
        h = self.table.horizontalHeader().height() + row_h * rows + frame + 4
        self.table.setFixedHeight(min(h, 130))

    def _on_table_edit(self, item):
        if self._suppress_table or item.column() != 1:
            return
        f = parse_hz(item.text())
        if f is None:
            self._refresh_table()      # unreadable, put the old value back
        else:
            self.set_cursor(f)

    # --------------------------------------------------------------- mouse

    def _busy(self):
        return self.toolbar.mode != ""

    def _near_cursor(self, event, px=8):
        """True when the pointer is within `px` pixels of the cursor line."""
        if self.cursor_f is None or event.inaxes is None:
            return False
        x_line = event.inaxes.transData.transform((self.cursor_f, 0))[0]
        return abs(event.x - x_line) <= px

    def _on_press(self, event):
        if event.inaxes is None or event.xdata is None or self._busy():
            return
        if event.button == 3:
            self._context_menu(event)
            return
        if event.button == 1:
            self._dragging = True
            self._set_grabbed(True)
            self.set_cursor(event.xdata)

    def _on_motion(self, event):
        if self._busy():
            return
        if self._dragging and event.inaxes is not None:
            self.set_cursor(event.xdata)
            return
        # Hover feedback: the pointer changes shape over the cursor line so
        # it is obvious the line can be grabbed.
        self.canvas.setCursor(Qt.SizeHorCursor if self._near_cursor(event)
                              else Qt.ArrowCursor)

    def _on_release(self, event):
        if self._dragging:
            self._dragging = False
            self._set_grabbed(False)

    def _set_grabbed(self, on):
        """Thicken and brighten the cursor while it is held."""
        for ln in self._vlines:
            ln.set_linewidth(2.2 if on else 1.0)
            ln.set_color("#ff3b30" if on else "#c8102e")
        for m in self._marks:
            m.set_markersize(7 if on else 5)
        self.canvas.setCursor(Qt.ClosedHandCursor if on else Qt.ArrowCursor)
        self.canvas.draw_idle()

    def _context_menu(self, event):
        if not self.traces:
            return
        menu = QMenu(self)
        for name in self.traces:
            sub = menu.addMenu(name)
            sub.addAction("Find max gain",
                          lambda n=name: self._find(n, "maxg"))
            sub.addAction("Find min gain",
                          lambda n=name: self._find(n, "ming"))
            sub.addAction("Find next 0 dB crossing",
                          lambda n=name: self._find(n, "zerog"))
            sub.addAction("Find previous 0 dB crossing",
                          lambda n=name: self._find(n, "zerog", -1))
            sub.addAction("Find max phase",
                          lambda n=name: self._find(n, "maxp"))
            sub.addAction("Find min phase",
                          lambda n=name: self._find(n, "minp"))
            sub.addAction("Find next 0\u00b0 crossing",
                          lambda n=name: self._find(n, "zerop"))
            sub.addAction("Find previous 0\u00b0 crossing",
                          lambda n=name: self._find(n, "zerop", -1))
        menu.addSeparator()
        menu.addAction("Clear cursor", self.clear_cursor)
        menu.exec(QCursor.pos())

    def _find(self, name, what, direction=1):
        """Move the cursor to a feature of `name`.

        Zero-crossing searches step to the next crossing beyond the cursor
        and wrap around, so every crossing is reachable -- the first
        implementation only ever found one of them.
        """
        f, g, p, _ = self.traces[name]
        y = g if what in ("maxg", "ming", "zerog") else p
        if what in ("maxg", "ming"):
            # Exclude Nyquist-image nulls (see _NULL_FLOOR_DB) so "find min
            # gain" lands on a real dip, not on whichever periodic null is
            # deepest.
            usable = y > _NULL_FLOOR_DB
            if not usable.any():
                usable = np.ones_like(y, dtype=bool)
            idx = np.flatnonzero(usable)
            y_search = y[usable]
            i = idx[int(np.argmax(y_search))] if what == "maxg" \
                else idx[int(np.argmin(y_search))]
            self.set_cursor(f[i])
            return
        if what == "maxp":
            self.set_cursor(f[int(np.argmax(y))])
            return
        if what == "minp":
            self.set_cursor(f[int(np.argmin(y))])
            return

        xs = zero_crossings(f, y)
        if not xs:
            self.window().statusBar().showMessage(
                f"{name}: no {'0 dB' if what == 'zerog' else '0\u00b0'} "
                f"crossing in this sweep", 4000)
            return
        nxt = step_crossing(xs, self.cursor_f, direction)
        self.set_cursor(nxt)
        self.window().statusBar().showMessage(
            f"{name}: crossing {xs.index(nxt) + 1} of {len(xs)} "
            f"at {fmt_hz(nxt)}", 4000)


IMAGE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images")


class ImageTab(QWidget):
    """Reference schematic, scaled to fit.

    Filenames are matched loosely: the '&' and the spaces in "Analog Type2 &
    Type3.png" survive a round trip through a shell or a rename inconsistently,
    so anything in images/ whose name contains the right keywords is accepted.
    """

    def __init__(self, filenames, keywords, fallback):
        super().__init__()
        self.filenames = list(filenames)      # tried first, in order
        self.keywords = [k.lower() for k in keywords]
        self.fallback = fallback
        self.pix = None
        self.path = None

        self.label = QLabel()
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setWordWrap(True)
        self.label.setStyleSheet("color:#666;")
        self.label.setMinimumSize(1, 1)

        self.btn = QPushButton("Select image\u2026")
        self.btn.setMaximumWidth(200)
        self.btn.clicked.connect(self._browse)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.label, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.btn)
        row.addStretch()
        lay.addLayout(row)

        self._find_image()

    def _candidates(self):
        """Exact filenames first, then anything matching the keywords."""
        if not os.path.isdir(IMAGE_DIR):
            return []
        present = sorted(os.listdir(IMAGE_DIR))
        lower = {n.lower(): n for n in present}
        out = []
        for want in self.filenames:
            real = lower.get(want.lower())
            if real:
                out.append(os.path.join(IMAGE_DIR, real))
        for name in present:
            if not name.lower().endswith((".png", ".jpg", ".jpeg", ".bmp",
                                          ".gif", ".webp")):
                continue
            path = os.path.join(IMAGE_DIR, name)
            if path in out:
                continue
            if all(k in name.lower() for k in self.keywords):
                out.append(path)
        return out

    def _find_image(self):
        for path in self._candidates():
            pix = QPixmap(path)
            if not pix.isNull():
                self.load(path)
                return
        listing = ""
        if os.path.isdir(IMAGE_DIR):
            names = sorted(os.listdir(IMAGE_DIR))
            listing = ("\n\nFiles found in that folder:\n  "
                       + ("\n  ".join(names) if names else "(folder is empty)"))
        else:
            listing = "\n\nThat folder does not exist."
        self.label.setText(
            f"{self.fallback}\n\nLooked in:\n{IMAGE_DIR}\n"
            f"for a file whose name contains: "
            f"{', '.join(self.keywords)}{listing}")

    def load(self, path):
        pix = QPixmap(path)
        if pix.isNull():
            return False
        self.pix = pix
        self.path = path
        self.label.setText("")
        self.btn.setVisible(False)      # nothing to choose once one is loaded
        self._rescale()
        return True

    def _browse(self):
        start = IMAGE_DIR if os.path.isdir(IMAGE_DIR) else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Select reference image", start,
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;All files (*)")
        if path and not self.load(path):
            QMessageBox.warning(self, "Image", f"Could not read {path}.")

    def _rescale(self):
        # Guard against scaling to a 1x1 pixmap before the tab has been laid
        # out; the widget reports zero width until it is first shown.
        if self.pix is None:
            return
        w = self.label.width() or self.width()
        h = self.label.height() or self.height()
        if w < 8 or h < 8:
            return
        self.label.setPixmap(self.pix.scaled(
            w - 8, h - 8, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()

    def showEvent(self, event):
        # A tab page can reach its final size while hidden, so no resizeEvent
        # ever arrives and the pixmap would stay at its placeholder scale.
        super().showEvent(event)
        self._rescale()


class Placeholder(QWidget):
    """Stands in for the two schematic reference tabs."""

    def __init__(self, text):
        super().__init__()
        lab = QLabel(text)
        lab.setAlignment(Qt.AlignCenter)
        lab.setWordWrap(True)
        lab.setStyleSheet("color:#666;")
        f = QFont()
        f.setPointSize(10)
        lab.setFont(f)
        lay = QVBoxLayout(self)
        lay.addWidget(lab)


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------

class CompensatorWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Compensator Design  {VERSION}")
        self.resize(1500, 860)

        self.plant = None          # PlantData or None
        self.result = None         # last DesignResult
        self._f = None             # analysis grid
        self._comp = None          # (gain, phase) of the compensator

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([430, 1070])
        self.setCentralWidget(split)

        self.statusBar().showMessage("Ready")
        self._sync_enabled()
        self._sync_manual_enabled()

    # ------------------------------------------------------------------ left

    def _build_left(self):
        self.left_tabs = QTabWidget()
        self.left_tabs.addTab(self._tab_auto(), "Auto Placement")
        self.left_tabs.addTab(self._tab_manual(), "Manual Placement")
        self.left_tabs.addTab(self._tab_mytf(), "MyTF")
        self.left_tabs.currentChanged.connect(self._on_left_tab)
        return self.left_tabs

    def _tab_auto(self):
        w = QWidget()
        v = QVBoxLayout(w)

        # --- input type
        gb_src = QGroupBox("Input type")
        vs = QVBoxLayout(gb_src)
        self.g_src, self.rb_own, self.rb_auto, row = radio_pair(
            "Own Measure", "Auto Measure")
        vs.addLayout(row)
        self.g_src.idToggled.connect(lambda *_: self._sync_enabled())

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.sb_plant_gain = num(-25.0, -400, 400, 4)
        self.sb_plant_phase = num(-120.0, -3600, 3600, 4)
        form.addRow("Plant Gain [dB]", self.sb_plant_gain)
        form.addRow("Plant Phase [\u00b0]", self.sb_plant_phase)
        vs.addLayout(form)
        v.addWidget(gb_src)

        # --- plant input format
        gb_fmt = QGroupBox("Plant File")
        vf = QVBoxLayout(gb_fmt)

        self.lbl_detect = QLabel("No file loaded.")
        self.lbl_detect.setWordWrap(True)
        self.lbl_detect.setStyleSheet("color:#555;")
        vf.addWidget(self.lbl_detect)

        # Stacked (label above combo) rather than side by side -- keeps the
        # widest item text ("Pre-offset by +90\u00b0") from forcing this row, and
        # the group box along with it, to a fixed minimum width.
        vf.addWidget(QLabel("Convention"))
        self.cmb_conv = QComboBox()
        self.cmb_conv.addItems(["Auto-detect",
                                "Plant transfer function",
                                "Pre-offset by +90\u00b0"])
        self.cmb_conv.setToolTip(
            "The k-factor needs the plant's own phase. A raw transfer "
            "function from a simulator or an FRA tends to 0\u00b0 at low "
            "frequency and needs the compensator integrator's \u221290\u00b0 "
            "removed. Some instruments export a curve already offset by "
            "+90\u00b0. Auto-detect reads the low-frequency asymptote.")
        self.cmb_conv.currentIndexChanged.connect(self._on_convention_changed)
        self.cmb_conv.setSizeAdjustPolicy(
            QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_conv.setMinimumContentsLength(8)
        vf.addWidget(self.cmb_conv)

        hp = QHBoxLayout()
        self.ed_path = QLineEdit()
        self.ed_path.setReadOnly(True)
        self.btn_file = QPushButton("Select File")
        self.btn_file.clicked.connect(self.on_select_file)
        self.lamp = Lamp()
        hp.addWidget(QLabel("Path"))
        hp.addWidget(self.ed_path, 1)
        vf.addLayout(hp)
        hb = QHBoxLayout()
        hb.addWidget(self.btn_file)
        hb.addWidget(self.lamp)
        hb.addStretch()
        vf.addLayout(hb)
        v.addWidget(gb_fmt)

        # --- error amplifier
        gb_amp = QGroupBox("Type of Error amplifier")
        va = QVBoxLayout(gb_amp)
        self.g_amp, self.rb_opamp, self.rb_ota, r3 = radio_pair("Opamp", "OTA")
        self.g_type, self.rb_t2, self.rb_t3, r4 = radio_pair("Type 2", "Type 3")
        self.g_dom, self.rb_dig, self.rb_ana, r5 = radio_pair(
            "Digital", "Analog")
        for g in (self.g_amp, self.g_type, self.g_dom):
            g.idToggled.connect(lambda *_: self._sync_enabled())
        va.addLayout(r3)
        va.addLayout(r4)
        va.addLayout(r5)

        self.cb_gdiv = QCheckBox("Include Gdiv in the\ncoefficients.")
        self.cb_gdiv.toggled.connect(lambda *_: self._sync_enabled())
        va.addWidget(self.cb_gdiv)

        fa = QFormLayout()
        fa.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.sb_fc = num(10000.0, 1e-6, 1e12, 6, 1000,
                        prefixes=HZ_PREFIXES, unit_names=("Hz",))
        self.sb_pm = num(45.0, -360, 360, 4)
        self.sb_ts = num(5e-6, 1e-15, 1e6, 15, 1e-6,
                        prefixes=SECONDS_PREFIXES, unit_names=("s",))
        self.sb_td = num(1e-6, 0.0, 1e6, 15, 1e-6,
                        prefixes=SECONDS_PREFIXES, unit_names=("s",))
        self.sb_r1 = num(10000.0, 1e-6, 1e12, 6, 1000,
                        prefixes=OHM_PREFIXES, unit_names=("R", "\u03a9"))
        self.sb_rb = num(5000.0, 1e-6, 1e12, 6, 1000,
                        prefixes=OHM_PREFIXES, unit_names=("R", "\u03a9"))
        self.sb_gm = num(2e-3, 1e-15, 1e6, 15, 1e-3,
                        prefixes=SIEMENS_PREFIXES, unit_names=("A/V",))
        fa.addRow("Cutoff Frequency [Hz]", self.sb_fc)
        fa.addRow("Phase Margin [\u00b0]", self.sb_pm)
        fa.addRow("Sampling Period [s]", self.sb_ts)
        fa.addRow("Time Delay [s]", self.sb_td)
        fa.addRow("R1 [\u03a9]", self.sb_r1)
        fa.addRow("Rb [\u03a9]", self.sb_rb)
        fa.addRow("Transconductance [A/V]", self.sb_gm)
        va.addLayout(fa)
        v.addWidget(gb_amp)

        self.btn_calc = QPushButton("Calculate compensator")
        self.btn_calc.setMinimumHeight(30)
        self.btn_calc.clicked.connect(self.on_calculate)
        v.addWidget(self.btn_calc)
        v.addStretch()

        lab = QLabel(VERSION)
        lab.setAlignment(Qt.AlignRight)
        lab.setStyleSheet("color:#888;")
        v.addWidget(lab)
        return w

    def _tab_manual(self):
        w = QWidget()
        v = QVBoxLayout(w)

        gb = QGroupBox("Topology")
        vg = QVBoxLayout(gb)
        self.mg_amp, self.mrb_opamp, self.mrb_ota, r1 = radio_pair(
            "Opamp", "OTA")
        self.mg_type, self.mrb_t2, self.mrb_t3, r2 = radio_pair(
            "Type 2", "Type 3")
        self.mg_dom, self.mrb_ana, self.mrb_dig, r3 = radio_pair(
            "Analog", "Digital")
        for g in (self.mg_amp, self.mg_type, self.mg_dom):
            g.idToggled.connect(lambda *_: self._sync_manual_enabled())
        vg.addLayout(r1)
        vg.addLayout(r2)
        vg.addLayout(r3)
        self.mcb_std = QCheckBox("Standard Components")
        self.mcb_std.toggled.connect(lambda *_: self._sync_manual_enabled())
        self.mcb_gdiv = QCheckBox("Include Gdiv in the\ncoefficients.")
        self.mcb_kfac = QCheckBox("Plot Kfactor Comp")
        self.mcb_kfac.toggled.connect(lambda *_: self.on_manual())
        vg.addWidget(self.mcb_std)
        vg.addWidget(self.mcb_gdiv)
        vg.addWidget(self.mcb_kfac)
        v.addWidget(gb)

        gb_pz = QGroupBox("Singularities [Hz]")
        f1 = QFormLayout(gb_pz)
        f1.setRowWrapPolicy(QFormLayout.WrapLongRows)
        _fz_kw = dict(prefixes=HZ_PREFIXES, unit_names=("Hz",))
        self.sp_fp0 = num(20000.0, 1e-6, 1e12, 6, 100, **_fz_kw)
        self.sp_fz1 = num(1300.0, 1e-6, 1e12, 6, 100, **_fz_kw)
        self.sp_fp2 = num(76000.0, 1e-6, 1e12, 6, 100, **_fz_kw)
        self.sp_fz2 = num(3600.0, 1e-6, 1e12, 6, 100, **_fz_kw)
        self.sp_fp3 = num(17000.0, 1e-6, 1e12, 6, 100, **_fz_kw)
        for lab, sp in (("Fp0", self.sp_fp0), ("Fz1", self.sp_fz1),
                        ("Fp2", self.sp_fp2), ("Fz2", self.sp_fz2),
                        ("Fp3", self.sp_fp3)):
            f1.addRow(lab, sp)
            sp.valueChanged.connect(lambda *_: self.on_manual())
        v.addWidget(gb_pz)

        gb_c = QGroupBox("Components")
        f2 = QFormLayout(gb_c)
        f2.setRowWrapPolicy(QFormLayout.WrapLongRows)
        _r_kw = dict(prefixes=OHM_PREFIXES, unit_names=("R", "\u03a9"))
        _c_kw = dict(prefixes=FARAD_PREFIXES, unit_names=("F",))
        self.sp_mr1 = num(10000.0, 1e-6, 1e12, 6, 1000, **_r_kw)
        self.sp_mrb = num(5000.0, 1e-6, 1e12, 6, 1000, **_r_kw)
        self.sp_mgm = num(2e-3, 1e-15, 1e6, 15, 1e-3,
                          prefixes=SIEMENS_PREFIXES, unit_names=("A/V",))
        self.sp_mts = num(5e-6, 1e-15, 1e6, 15, 1e-6,
                          prefixes=SECONDS_PREFIXES, unit_names=("s",))
        self.sp_c1 = num(0.668e-9, 1e-18, 1e6, 18, 1e-9, **_c_kw)
        self.sp_c2 = num(0.0118e-9, 1e-18, 1e6, 18, 1e-9, **_c_kw)
        self.sp_r2 = num(181000.0, 1e-6, 1e12, 6, 1000, **_r_kw)
        self.sp_c3 = num(1e-9, 1e-18, 1e6, 18, 1e-9, **_c_kw)
        self.sp_r3 = num(10000.0, 1e-6, 1e12, 6, 1000, **_r_kw)
        for lab, sp in (("R1 [\u03a9]", self.sp_mr1), ("Rb [\u03a9]", self.sp_mrb),
                        ("Gm [A/V]", self.sp_mgm), ("Ts [s]", self.sp_mts),
                        ("C1 [F]", self.sp_c1), ("C2 [F]", self.sp_c2),
                        ("R2 [\u03a9]", self.sp_r2), ("C3 [F]", self.sp_c3),
                        ("R3 [\u03a9]", self.sp_r3)):
            f2.addRow(lab, sp)
            sp.valueChanged.connect(lambda *_: self.on_manual())
        v.addWidget(gb_c)

        f3 = QFormLayout()
        f3.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.sp_center = num(10000.0, 1e-6, 1e12, 6, 100,
                             prefixes=HZ_PREFIXES_NO_MILLI, unit_names=("Hz",))
        self.sp_center.valueChanged.connect(lambda *_: self.on_manual())
        f3.addRow("Plot center Frequency [Hz]", self.sp_center)
        v.addLayout(f3)
        v.addStretch()
        return w

    def _tab_mytf(self):
        """Two-way transfer-function entry.

        Coefficients -> roots, or roots -> coefficients. Either way the result
        is drawn on the Compensator axes.
        """
        w = QWidget()
        v = QVBoxLayout(w)

        gb_mode = QGroupBox("Direction")
        vm = QVBoxLayout(gb_mode)
        self.tf_group, self.tf_rb_coef, self.tf_rb_roots, rowm = radio_pair(
            "Coefficients \u2192 poles/zeros", "Poles/zeros \u2192 coefficients",
            vertical=True)
        vm.addLayout(rowm)
        self.tf_group.idToggled.connect(lambda *_: self._sync_mytf())
        fm = QFormLayout()
        fm.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.tf_gain = num(1.0, -1e12, 1e12, 6)
        self.tf_integ = num(0, 0, 8, 0, 1)
        self.tf_nord = num(1, 0, 8, 0, 1)
        self.tf_dord = num(2, 0, 8, 0, 1)
        fm.addRow("Low-frequency gain G", self.tf_gain)
        fm.addRow("Integrators (poles at 0)", self.tf_integ)
        fm.addRow("Order of N(s)", self.tf_nord)
        fm.addRow("Order of D(s)", self.tf_dord)
        vm.addLayout(fm)
        for sp in (self.tf_gain, self.tf_integ, self.tf_nord, self.tf_dord):
            sp.valueChanged.connect(lambda *_: self._sync_mytf())
        v.addWidget(gb_mode)

        self.tf_tabs = QTabWidget()

        # --- coefficient entry, descending powers of s
        cw = QWidget()
        cv = QVBoxLayout(cw)
        lbl_coef = QLabel("Coefficients, highest power of s first")
        lbl_coef.setWordWrap(True)
        cv.addWidget(lbl_coef)
        self.tf_num_tab = QTableWidget(0, 2)
        self.tf_den_tab = QTableWidget(0, 2)
        for t, lab in ((self.tf_num_tab, "N(s)"), (self.tf_den_tab, "D(s)")):
            t.setHorizontalHeaderLabels(["Term", "Coefficient"])
            t.horizontalHeader().setStretchLastSection(True)
            t.verticalHeader().setVisible(False)
            t.setMaximumHeight(190)
            cv.addWidget(QLabel(lab))
            cv.addWidget(t)
        self.tf_tabs.addTab(cw, "Coefficients")

        # --- root entry, frequency and Q
        rw = QWidget()
        rv = QVBoxLayout(rw)
        lbl_root = QLabel("Blank Q means a real root; a value gives a "
                          "conjugate pair at that natural frequency")
        lbl_root.setWordWrap(True)
        rv.addWidget(lbl_root)
        self.tf_z_tab = QTableWidget(0, 2)
        self.tf_p_tab = QTableWidget(0, 2)
        for t, lab in ((self.tf_z_tab, "Zeros"), (self.tf_p_tab, "Poles")):
            t.setHorizontalHeaderLabels(["Frequency", "Q"])
            t.horizontalHeader().setStretchLastSection(True)
            t.verticalHeader().setVisible(False)
            t.setMaximumHeight(190)
            rv.addWidget(QLabel(lab))
            rv.addWidget(t)
        self.tf_tabs.addTab(rw, "Poles / zeros")
        v.addWidget(self.tf_tabs)

        fh = QFormLayout()
        fh.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.tf_center = num(1000.0, 1e-6, 1e12, 6, 100,
                             prefixes=HZ_PREFIXES_NO_MILLI, unit_names=("Hz",))
        fh.addRow("Plot center Frequency [Hz]", self.tf_center)
        v.addLayout(fh)

        hb = QHBoxLayout()
        btn = QPushButton("Compute and plot")
        btn.setMinimumHeight(28)
        btn.clicked.connect(self.on_mytf)
        hb.addWidget(btn)
        v.addLayout(hb)

        self.tf_out = QPlainTextEdit()
        self.tf_out.setReadOnly(True)
        self.tf_out.setFont(QFont("Consolas, Menlo, monospace", 9))
        self.tf_out.setMinimumHeight(150)
        v.addWidget(self.tf_out)
        v.addStretch()

        self._sync_mytf()
        return w

    # ------------------------------------------------------------- MyTF

    def _sync_mytf(self):
        """Resize the tables to the requested orders and set editability."""
        coef_mode = self.tf_rb_coef.isChecked()
        self.tf_tabs.setCurrentIndex(0 if coef_mode else 1)
        n, d = int(self.tf_nord.value()), int(self.tf_dord.value())
        k = int(self.tf_integ.value())

        for t, order in ((self.tf_num_tab, n), (self.tf_den_tab, d)):
            t.blockSignals(True)
            t.setRowCount(order + 1)
            for r in range(order + 1):
                power = order - r
                lab = QTableWidgetItem(
                    "s^%d" % power if power > 1 else ("s" if power == 1 else "1"))
                lab.setFlags(lab.flags() & ~Qt.ItemIsEditable)
                t.setItem(r, 0, lab)
                if t.item(r, 1) is None:
                    t.setItem(r, 1, QTableWidgetItem(
                        "1" if power == 0 else "0"))
                it = t.item(r, 1)
                it.setFlags(it.flags() | Qt.ItemIsEditable if coef_mode
                            else it.flags() & ~Qt.ItemIsEditable)
            t.blockSignals(False)

        # In root mode the denominator order includes the integrators, which
        # are entered separately, so the pole table holds the rest.
        for t, order in ((self.tf_z_tab, n), (self.tf_p_tab, max(0, d - k))):
            t.blockSignals(True)
            rows = t.rowCount()
            t.setRowCount(order)
            for r in range(order):
                for c in (0, 1):
                    if t.item(r, c) is None:
                        t.setItem(r, c, QTableWidgetItem(
                            "1 kHz" if c == 0 and r >= rows else
                            (t.item(r, c).text() if t.item(r, c) else "")))
                    it = t.item(r, c)
                    it.setFlags(it.flags() | Qt.ItemIsEditable if not coef_mode
                                else it.flags() & ~Qt.ItemIsEditable)
            t.blockSignals(False)

    def _read_coeffs(self, table):
        out = []
        for r in range(table.rowCount()):
            it = table.item(r, 1)
            txt = it.text().strip().replace(",", ".") if it else "0"
            try:
                out.append(float(txt) if txt else 0.0)
            except ValueError:
                raise TFError(f"'{txt}' is not a number.")
        return out

    def _read_factors(self, table):
        out = []
        for r in range(table.rowCount()):
            fi, qi = table.item(r, 0), table.item(r, 1)
            f = parse_hz(fi.text()) if fi and fi.text().strip() else None
            if f is None:
                raise TFError(f"Row {r + 1}: '{fi.text() if fi else ''}' is "
                              f"not a frequency.")
            qt = qi.text().strip().replace(",", ".") if qi else ""
            q = None
            if qt:
                try:
                    q = float(qt)
                except ValueError:
                    raise TFError(f"Row {r + 1}: Q '{qt}' is not a number.")
            out.append(Factor(f=f, q=q))
        return out

    def _write_coeffs(self, table, coeffs):
        table.blockSignals(True)
        table.setRowCount(len(coeffs))
        order = len(coeffs) - 1
        for r, c in enumerate(coeffs):
            power = order - r
            lab = QTableWidgetItem(
                "s^%d" % power if power > 1 else ("s" if power == 1 else "1"))
            lab.setFlags(lab.flags() & ~Qt.ItemIsEditable)
            table.setItem(r, 0, lab)
            it = QTableWidgetItem(f"{c:.10g}")
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            table.setItem(r, 1, it)
        table.blockSignals(False)

    def _write_factors(self, table, factors):
        table.blockSignals(True)
        table.setRowCount(len(factors))
        for r, fac in enumerate(factors):
            for c, txt in ((0, fmt_hz(fac.f)),
                           (1, f"{fac.q:.6g}" if fac.is_pair else "")):
                it = QTableWidgetItem(txt)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                table.setItem(r, c, it)
        table.blockSignals(False)

    def on_mytf(self):
        try:
            if self.tf_rb_coef.isChecked():
                tf = from_coefficients(self._read_coeffs(self.tf_num_tab),
                                       self._read_coeffs(self.tf_den_tab))
                self._write_factors(self.tf_z_tab, tf.zeros)
                self._write_factors(self.tf_p_tab, tf.poles)
                num, den = to_coefficients(tf)
            else:
                tf = TF(gain=float(self.tf_gain.value()),
                        integrators=int(self.tf_integ.value()),
                        zeros=self._read_factors(self.tf_z_tab),
                        poles=self._read_factors(self.tf_p_tab))
                num, den = to_coefficients(tf)
                self._write_coeffs(self.tf_num_tab, num)
                self._write_coeffs(self.tf_den_tab, den)

            for sp, val in ((self.tf_nord, tf.n_order),
                            (self.tf_dord, tf.d_order),
                            (self.tf_integ, tf.integrators)):
                sp.blockSignals(True)
                sp.setValue(val)          # report the order actually built
                sp.blockSignals(False)
            self.tf_gain.blockSignals(True)
            self.tf_gain.setValue(tf.gain)
            self.tf_gain.blockSignals(False)

            # Grid first: a high-Q pair is narrower than a plain log step, so
            # the response has to be sampled on a grid refined around it
            # before anything is reported about the peak.
            centre = self.tf_center.value()
            f = plot_grid(tf, centre, decades=3)
            g, p = response(tf, f)

            lines = describe(tf) + [
                "", "N(s) = " + format_polynomial(num),
                "D(s) = " + format_polynomial(den)]

            hi_q = [fac for fac in list(tf.poles) + list(tf.zeros)
                    if fac.is_pair and fac.q > 20]
            if hi_q:
                lines += ["", "High-Q features (grid refined around these):"]
                lines += [f"    {fac.f:.6g} Hz, Q = {fac.q:.4g}, "
                          f"bandwidth {fac.f / fac.q:.4g} Hz" for fac in hi_q]
                i_pk = int(np.argmax(g))
                i_nt = int(np.argmin(g))
                lines.append(f"    peak {fmt_num(g[i_pk])} dB at {fmt_hz(f[i_pk])}")
                lines.append(f"    notch {fmt_num(g[i_nt])} dB at {fmt_hz(f[i_nt])}")
            if not tf.is_proper:
                lines += ["", "Warning: N(s) is higher order than D(s); this "
                              "is not physically realisable."]
            text = "\n".join(lines)
            self.tf_out.setPlainText(text)
            # The Compensator tab's panel would otherwise still show the last
            # k-factor design while a MyTF curve is on the axes.
            self.txt_out.setPlainText(text)

            self.plot_comp.clear()
            self.plot_comp.plot(f, g, p, label="MyTF", color="tab:purple",
                                marker_f=centre)
            self.right_tabs.setCurrentIndex(1)
            self.ro_gain.setText(fmt_num(interp_log(f, g, centre)))
            self.ro_boost.setText(fmt_num(interp_log(f, p, centre)))
            msg = f"MyTF: order {tf.n_order}/{tf.d_order}, {f.size} grid points"
            if hi_q:
                msg += f", refined around {len(hi_q)} high-Q feature(s)"
            self.statusBar().showMessage(msg, 6000)
        except (TFError, ValueError) as exc:
            self.tf_out.setPlainText(f"Error: {exc}")
            self.statusBar().showMessage(f"MyTF: {exc}", 6000)

    # ----------------------------------------------------------------- right

    def _build_right(self):
        self.right_tabs = QTabWidget()

        self.plot_plant = BodePair()
        self.ro_gain_fc = readout()
        self.ro_phase_fc = readout()
        self.right_tabs.addTab(
            self._with_readouts(self.plot_plant,
                                [("Gain at Fc [dB]", self.ro_gain_fc),
                                 ("Phase at Fc [\u00b0]", self.ro_phase_fc)]),
            "Plant")

        self.plot_comp = BodePair()
        self.ro_gain = readout()
        self.ro_boost = readout()
        self.txt_out = QPlainTextEdit()
        self.txt_out.setReadOnly(True)
        self.txt_out.setMaximumHeight(135)   # was 190 -- ~29% shorter
        self.txt_out.setFont(QFont("Consolas, Menlo, monospace", 9))
        self.right_tabs.addTab(
            self._with_readouts(self.plot_comp,
                                [("Gain [dB]", self.ro_gain),
                                 ("Boost at Fc [\u00b0]", self.ro_boost)],
                                extra=self.txt_out),
            "Compensator")

        self.plot_ol = BodePair()
        self.ro_pm = readout()
        self.ro_pm_f = readout()
        self.ro_gm = readout()
        self.ro_gm_f = readout()
        self.right_tabs.addTab(
            self._with_readouts(self.plot_ol,
                                [("Phase Margin [\u00b0]", self.ro_pm),
                                 ("at [Hz]", self.ro_pm_f),
                                 ("Gain Margin [dB]", self.ro_gm),
                                 ("at [Hz]", self.ro_gm_f)]),
            "OpenLoop")

        self.right_tabs.addTab(
            ImageTab(["TAB_4.png", "Analog Type2 & Type3.png"], ["analog"],
                     "Analog Type 2 & Type 3 reference schematics"),
            "Analog Type2 && Type3")
        self.right_tabs.addTab(
            ImageTab(["TAB_5.png", "Digital Type2 & Type3.png"], ["digital"],
                     "Digital Type 2 & Type 3 reference schematics"),
            "Digital Type2 && Type3")
        return self.right_tabs

    def _with_readouts(self, plot, pairs, extra=None):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(plot, 1)
        if extra is not None:
            v.addWidget(extra)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color:#ccc;")
        v.addWidget(line)
        g = QGridLayout()
        for i, (lab, ed) in enumerate(pairs):
            g.addWidget(QLabel(lab), 0, i * 2, alignment=Qt.AlignRight)
            g.addWidget(ed, 0, i * 2 + 1)
        g.setColumnStretch(len(pairs) * 2, 1)
        v.addLayout(g)
        return w

    # ------------------------------------------------------------- enabling

    def _sync_enabled(self):
        own = self.rb_own.isChecked()
        digital = self.rb_dig.isChecked()
        ota = self.rb_ota.isChecked()

        self.sb_plant_gain.setEnabled(own)
        self.sb_plant_phase.setEnabled(own)
        for wdg in (self.cmb_conv, self.btn_file, self.ed_path):
            wdg.setEnabled(not own)
        self.lamp.setEnabled(not own)

        self.sb_ts.setEnabled(digital)
        self.sb_td.setEnabled(digital)
        self.sb_gm.setEnabled(ota)
        # Gdiv only means anything for the digital coefficient export.
        self.cb_gdiv.setEnabled(digital)
        if not digital and self.cb_gdiv.isChecked():
            self.cb_gdiv.setChecked(False)
        self.sb_r1.setEnabled(not digital or self.cb_gdiv.isChecked())
        # Rb sets the OTA's input divider. It is also needed when Gdiv is
        # folded into the coefficients, since Gdiv = Rb/(R1+Rb) -- so the
        # rule is "OTA, or Gdiv requested", not "OTA" alone.
        self.sb_rb.setEnabled(ota or self.cb_gdiv.isChecked())

    def _sync_manual_enabled(self):
        std = self.mcb_std.isChecked()
        t3 = self.mrb_t3.isChecked()
        ota = self.mrb_ota.isChecked()
        dig = self.mrb_dig.isChecked()

        for sp in (self.sp_fp0, self.sp_fz1, self.sp_fp2):
            sp.setEnabled(not std)
        for sp in (self.sp_fz2, self.sp_fp3):
            sp.setEnabled(not std and t3)
        for sp in (self.sp_c1, self.sp_c2, self.sp_r2):
            sp.setEnabled(std)
        for sp in (self.sp_c3, self.sp_r3):
            sp.setEnabled(std and t3)
        self.sp_mrb.setEnabled(ota)
        self.sp_mgm.setEnabled(ota)
        self.sp_mts.setEnabled(dig)
        self.mcb_gdiv.setEnabled(dig)
        self.on_manual()

    def _on_left_tab(self, idx):
        if idx == 0 and self.result is not None:
            self.on_calculate()
        elif idx == 1:
            self.on_manual()

    # ------------------------------------------------------------- gathering

    def _si(self):
        """Auto-tab widget values converted to SI."""
        return dict(
            fc=self.sb_fc.value(),
            phase_margin_deg=self.sb_pm.value(),
            R1=self.sb_r1.value(),
            Rb=self.sb_rb.value(),
            gm=self.sb_gm.value(),
            Ts=self.sb_ts.value(),
            T_delay=self.sb_td.value(),
            amp=ErrorAmp.OPAMP if self.rb_opamp.isChecked() else ErrorAmp.OTA,
            ctype=CompType.TYPE2 if self.rb_t2.isChecked() else CompType.TYPE3,
            domain=Domain.DIGITAL if self.rb_dig.isChecked() else Domain.ANALOG,
            phase_format=self._phase_format(),
            include_gdiv=self.cb_gdiv.isChecked(),
        )

    # -------------------------------------------------------------- actions

    def on_select_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select plant frequency response", "",
            "Data files (*.csv *.txt *.tsv *.dat);;All files (*)")
        if not path:
            return
        try:
            self.plant = read_plant(path)          # layout detected from file
        except (PlantImportError, OSError) as exc:
            self.plant = None
            self.lamp.set_state(False)
            self.ed_path.setText("")
            self.lbl_detect.setText("Could not read the file.")
            self.plot_plant.clear()
            QMessageBox.critical(self, "Invalid File", str(exc))
            return

        self.ed_path.setText(path)
        self.lamp.set_state(True)
        d = self.plant
        self.plot_plant.clear()
        self.plot_plant.plot(d.f_grid, d.gain_grid, d.phase_grid, label="Plant")
        self._show_detection(d)
        msg = f"{d.n_points} points \u2014 {d.detected}"
        self.statusBar().showMessage(msg)
        if d.notes:
            QMessageBox.information(self, "Import notes",
                                    msg + "\n\n\u2022 " + "\n\u2022 ".join(d.notes))

    def _phase_format(self):
        """Convention in force: the override if set, else what was detected."""
        i = self.cmb_conv.currentIndex()
        if i == 1:
            return PhaseFormat.LT_QSPICE
        if i == 2:
            return PhaseFormat.BODE100
        if self.plant is not None and self.plant.phase_format is not None:
            return self.plant.phase_format
        return PhaseFormat.LT_QSPICE

    def _show_detection(self, d):
        conv = ("plant transfer function"
                if d.phase_format is PhaseFormat.LT_QSPICE
                else "pre-offset by +90\u00b0")
        warn = "" if d.phase_confident else "  \u26a0 low confidence"
        self.lbl_detect.setText(
            f"<b>Detected:</b> {d.detected}<br>"
            f"<span style='color:#777'>{d.layout_reason}</span><br>"
            f"<b>Convention:</b> {conv}{warn}<br>"
            f"<span style='color:#777'>{d.phase_reason}</span>")

    def _on_convention_changed(self, *_):
        if self.plant is not None and self.result is not None:
            self.on_calculate()

    def on_calculate(self):
        try:
            p = self._si()
            fc = p["fc"]

            if self.rb_auto.isChecked():
                if self.plant is None:
                    QMessageBox.warning(self, "No plant data",
                                        "Load a plant file, or switch to "
                                        "Own Measure.")
                    return
                g_fc, ph_fc = self.plant.at(fc)
                f = self.plant.f_grid
                plant_g, plant_p = self.plant.gain_grid, self.plant.phase_grid
            else:
                g_fc = self.sb_plant_gain.value()
                ph_fc = self.sb_plant_phase.value()
                f = synthetic_grid(fc)
                plant_g = np.full_like(f, g_fc)
                plant_p = np.full_like(f, ph_fc)

            # The full imported (or synthetic) sweep is plotted as-is, Nyquist
            # images included -- BodePair's autoscale already knows to ignore
            # the periodic nulls a digital compensator's gain genuinely has
            # at fs/2, 3*fs/2, ... (see _NULL_FLOOR_DB) rather than the old
            # approach of cropping the x-axis to below the first one.
            self.ro_gain_fc.setText(fmt_num(g_fc))
            self.ro_phase_fc.setText(fmt_num(ph_fc))

            res = design(fc, g_fc, ph_fc, p["phase_margin_deg"],
                         p["amp"], p["ctype"], p["domain"], p["phase_format"],
                         R1=p["R1"], Rb=p["Rb"], gm=p["gm"], Ts=p["Ts"],
                         T_delay=p["T_delay"],
                         include_gdiv=p["include_gdiv"], emit_warnings=False)
            self.result = res
            self._f = f

            cg, cp = compensator_response(res, f, p["domain"])
            self._comp = (cg, cp)

            self.plot_plant.clear()
            self.plot_plant.plot(f, plant_g, plant_p, label="Plant",
                                 marker_f=fc)
            self.plot_comp.clear()
            self.plot_comp.plot(f, cg, cp + 90.0, label="AutoP Comp",
                                color="tab:blue", marker_f=fc)

            self.ro_gain.setText(fmt_num(interp_log(f, cg, fc)))
            self.ro_boost.setText(fmt_num(interp_log(f, cp, fc) + 90.0))

            self._show_output(res, p)
            self._update_openloop(f, plant_g, plant_p, cg, cp, p)

            bits = [f"Boost {fmt_num(res.boost_deg)}\u00b0", f"K {fmt_num(res.K)}"]
            if not res.realisable:
                bits.append("NOT REALISABLE \u2014 see Compensator tab")
            self.statusBar().showMessage("   |   ".join(bits))

        except Exception as exc:              # noqa: BLE001 -- mirror the app
            QMessageBox.critical(self, "Error Message",
                                 f"{exc}\n\n{traceback.format_exc()}")

    def on_manual(self):
        if not hasattr(self, "sp_fp0"):
            return
        try:
            amp = ErrorAmp.OPAMP if self.mrb_opamp.isChecked() else ErrorAmp.OTA
            dom = Domain.DIGITAL if self.mrb_dig.isChecked() else Domain.ANALOG
            t3 = self.mrb_t3.isChecked()
            R1 = self.sp_mr1.value()
            Rb = self.sp_mrb.value()
            gm = self.sp_mgm.value()
            Ts = self.sp_mts.value()

            if self.mcb_std.isChecked():
                from compensator_core import (Components,
                                              components_to_pz_opamp,
                                              components_to_pz_ota)
                vals = {"C1": self.sp_c1.value(),
                        "C2": self.sp_c2.value(),
                        "R2": self.sp_r2.value()}
                if t3:
                    vals["C3"] = self.sp_c3.value()
                    vals["R3"] = self.sp_r3.value()
                c = Components(vals)
                pz = (components_to_pz_opamp(c, R1) if amp is ErrorAmp.OPAMP
                      else components_to_pz_ota(c, R1, Rb, gm))
            else:
                pz = PoleZero(wp0=TWO_PI * self.sp_fp0.value(),
                              wz1=TWO_PI * self.sp_fz1.value(),
                              wp2=TWO_PI * self.sp_fp2.value())
                if t3:
                    pz.wz2 = TWO_PI * self.sp_fz2.value()
                    pz.wp3 = TWO_PI * self.sp_fp3.value()

            res = manual_design(pz, amp, dom, R1=R1, Rb=Rb, gm=gm, Ts=Ts,
                                include_gdiv=self.mcb_gdiv.isChecked())

            centre = self.sp_center.value()
            f = self._f if (self._f is not None and self.mcb_kfac.isChecked()) \
                else synthetic_grid(centre)
            cg, cp = compensator_response(res, f, dom)

            self.plot_comp.clear()
            if self.mcb_kfac.isChecked() and self._comp is not None:
                agc, apc = self._comp
                self.plot_comp.plot(self._f, agc, apc + 90.0,
                                    label="AutoP Comp", color="tab:cyan")
            self.plot_comp.plot(f, cg, cp + 90.0, label="Manual Comp",
                                color="tab:blue")

            # The reported boost is "at the peak phase". For a digital
            # design that search has to stay inside the first Nyquist band --
            # beyond it the response is just a periodic image, and phase
            # unwrap can drift past the real peak without meaning anything
            # physically -- even though the plot above shows the full sweep.
            if dom is Domain.DIGITAL and Ts:
                band = f < nyquist_limit(Ts)
                cp_search = np.where(band, cp, -np.inf) if band.any() else cp
            else:
                cp_search = cp
            i = int(np.argmax(cp_search))
            self.ro_gain.setText(fmt_num(cg[i]))
            self.ro_boost.setText(fmt_num(cp[i] + 90.0))
            self._show_output(res, None, manual=True)
        except Exception as exc:              # noqa: BLE001
            self.statusBar().showMessage(f"Manual placement: {exc}")

    # --------------------------------------------------------------- output

    def _show_output(self, res, p, manual=False):
        lines = []
        if not manual:
            lines += [f"Boost   = {fmt_num(res.boost_deg)} deg",
                      f"K       = {fmt_num(res.K)}"]
            if res.phase_loss_deg:
                lines.append(f"P_loss  = {fmt_num(res.phase_loss_deg)} deg")
        lines.append("")
        lines.append("Singularities")
        for k, v in res.pz.as_hz().items():
            lines.append(f"  {k:<5} {fmt_hz(v):>14}")

        if res.components is not None:
            lines += ["", "Components"] + \
                     ["  " + t for t in format_components(res.components)]
        if res.discrete is not None:
            lines += ["", "Coefficients"] + \
                     ["  " + s for s in res.discrete.as_defines(pad_to=4)]
        if res.warnings:
            lines += ["", "Realisability"]
            for w in res.warnings:
                tag = "!!" if w.severity is Severity.CRITICAL else " *"
                lines.append(f" {tag} {w.message}")
            if res.discrete is not None:
                lines.append(
                    f"    Nyquist = {fmt_num(nyquist_limit(res.discrete.Ts)/1e3)} kHz")
        self.txt_out.setPlainText("\n".join(lines))

    def _update_openloop(self, f, plant_g, plant_p, cg, cp, p):
        self.plot_ol.clear()
        if self.rb_own.isChecked():
            # Original blanks these: a single measured point cannot define a
            # loop shape away from fc.
            for ed in (self.ro_pm, self.ro_pm_f, self.ro_gm, self.ro_gm_f):
                ed.setText("")
            return

        g_ol, p_ol = open_loop(f, plant_g, plant_p, cg, cp,
                               p["domain"], p["phase_format"],
                               Ts=p["Ts"], T_delay=p["T_delay"], fc=p["fc"])
        self.plot_ol.plot(f, g_ol, p_ol, label="Open loop", marker_f=p["fc"])

        pm = phase_margin(f, g_ol, p_ol, domain=p["domain"], Ts=p["Ts"])
        gm_ = gain_margin(f, g_ol, p_ol, domain=p["domain"], Ts=p["Ts"])
        self.ro_pm.setText(fmt_num(pm.value) if pm.found else "\u2014")
        self.ro_pm_f.setText(fmt_num(pm.frequency) if pm.found else "\u2014")
        self.ro_gm.setText(fmt_num(gm_.value) if gm_.found else "\u2014")
        self.ro_gm_f.setText(fmt_num(gm_.frequency) if gm_.found else "\u2014")


def main():
    app = QApplication(sys.argv)
    win = CompensatorWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
