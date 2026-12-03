"""
spo2_cal.py - named SpO2 calibrations for the raw-PPG estimate.

Every calibration is a curve   SpO2 = A - B R + C R^2   (C = 0 for a line;
R = ratio of ratios, see processing.ppg_hr_spo2 and processing.spo2_curve).

Built in (always in the dropdown, never saved to the file):
  "No calibration"   textbook line 110 - 25 R
  "Maxim MAX30102"   Maxim's RD117 reference-firmware curve, also shipped in
                     the SparkFun MAX3010x library:
                     SpO2 = 94.845 + 30.354 R - 45.060 R^2

New calibrations come from Home > "Run SpO2 calibration": about 60 s at rest,
quality-checked 10 s windows, and an OFFSET-only fit. The selected curve is
the base: its shape (B, C) is kept and only A moves, so that the mean SpO2
over the good windows equals the reference (a finger oximeter reading, or an
assumed 97 % when the box is blank). The library lives in
spo2_calibrations.json next to this file.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

import numpy as np

import processing as P

HERE = os.path.dirname(os.path.abspath(__file__))
LIB_PATH = os.path.join(HERE, "spo2_calibrations.json")
UNCAL = "No calibration (textbook 110 - 25 R)"
MAXIM = "Maxim MAX30102 curve (RD117 / SparkFun)"
OLD_UNCAL_NAMES = ("Uncalibrated (110 - 25 R)",)   # saved settings from older versions


@dataclass
class SpO2Cal:
    name: str
    a: float
    b: float = 25.0
    n: int = 0
    rmse: float = float("nan")         # in-sample error vs finger oximeter, % (old Calibration tab only)
    spo2_range: str = ""               # reference SpO2 used, e.g. "97 % (assumed)"
    r_range: str = ""
    created: str = ""
    note: str = ""
    c: float = 0.0                     # quadratic term; 0 = straight line
    base: str = ""                     # built-in curve this one was offset from
    offset: float = float("nan")       # A_new - A_base, %
    builtin: bool = False

    def label(self):
        return self.name

    def is_builtin(self):
        return self.builtin

    def spo2(self, r):
        return P.spo2_curve(r, self.a, self.b, self.c)

    def latex(self) -> str:
        s = rf"\mathrm{{SpO_2}}={self.a:.2f}"
        s += rf"{'-' if self.b >= 0 else '+'}{abs(self.b):.5g}\,R"
        if self.c:
            s += rf"{'+' if self.c >= 0 else '-'}{abs(self.c):.5g}\,R^2"
        return s

    def r_at_100(self) -> float:
        """Largest R that still reads >= 100 % (NaN if the curve never reaches 100)."""
        rs = np.linspace(0, 4, 4001)
        hit = rs[self.spo2(rs) >= 100]
        return float(hit.max()) if len(hit) else float("nan")

    def _r100_text(self):
        r = self.r_at_100()
        return f"whenever R < {r:.2f}" if r == r else "never (curve peaks below 100 %)"

    def breakdown(self) -> list[tuple[str, str]]:
        """(label, text) rows for the Home calibration panel."""
        if self.is_builtin():
            rows = [("Fit", "None: a published curve, not fitted to this sensor or the neck."),
                    ("Reads 100 %", self._r100_text())]
            if self.note:
                rows.append(("Source", self.note))
            return rows
        rows = []
        if self.base:
            d = self.offset
            rows.append(("Base", f"{self.base}; shape kept, offset {d:+.2f} %" if d == d else self.base))
        rows.append(("Fit", f"{self.n} good 10 s window(s)" + (f", reference {self.spo2_range}" if self.spo2_range else "")
                     + (f", R {self.r_range}" if self.r_range else "")
                     + (f"; error (RMSE) {self.rmse:.1f} %" if self.rmse == self.rmse else "")))
        rows.append(("Reads 100 %", self._r100_text()))
        if self.created:
            rows.append(("Made", self.created))
        if self.note:
            rows.append(("Note", self.note))
        return rows

    def describe(self):
        return f"{self.name}: SpO2 = {self.a:.3f} - {self.b:g} R + {self.c:g} R^2"


BUILTINS = [
    SpO2Cal(UNCAL, 110.0, 25.0, builtin=True,
            note="Common textbook straight-line approximation; not specific to any sensor."),
    SpO2Cal(MAXIM, P.MAXIM_RD117[0], P.MAXIM_RD117[1], c=P.MAXIM_RD117[2], builtin=True,
            note="Maxim Integrated RD117 reference firmware for the MAX30102 (2016), reused by the "
                 "SparkFun MAX3010x library. Maxim's R uses peak AC and max DC; this GUI uses std AC and "
                 "mean DC, so expect a constant offset: run a calibration on top of it. Held at 99.96 % "
                 "for R < 0.34, where the quadratic would turn back down."),
]
BUILTIN = BUILTINS[0]
_KNOWN = {f.name for f in fields(SpO2Cal)}


def builtin(name: str) -> SpO2Cal | None:
    return next((c for c in BUILTINS if c.name == name), None)


def load() -> list[SpO2Cal]:
    cals = list(BUILTINS)
    names = {c.name for c in cals}
    try:
        with open(LIB_PATH, encoding="utf-8") as f:
            for d in json.load(f):
                d = {k: v for k, v in d.items() if k in _KNOWN}
                d["builtin"] = False
                for k in ("rmse", "offset"):
                    if d.get(k) is None and k in d:
                        d[k] = float("nan")
                if d.get("name") in names:
                    continue
                cals.append(SpO2Cal(**d))
    except (OSError, ValueError, TypeError):
        pass
    return cals


def save(cals: list[SpO2Cal]):
    data = [asdict(c) for c in cals if not c.builtin]
    for d in data:
        d.pop("builtin", None)
        for k in ("rmse", "offset"):
            if d[k] != d[k]:          # NaN is not valid JSON
                d[k] = None
    with open(LIB_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
