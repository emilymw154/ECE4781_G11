"""
spo2_cal.py - named SpO2 calibrations for the raw-PPG estimate.

Every calibration is a straight line   SpO2 = A - B * R
(R = ratio of ratios, see processing.ppg_hr_spo2). "Uncalibrated" is the
textbook A = 110, B = 25.

New calibrations are made on the Calibration tab with a FIXED slope B = 25
and a fitted intercept A = median(SpO2_finger + 25 R) (one reading is enough;
no SpO2 range is needed). The library lives in spo2_calibrations.json next to
this file, so it travels with the code; the Home tab's dropdown picks which
one the GUI uses.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
LIB_PATH = os.path.join(HERE, "spo2_calibrations.json")
UNCAL = "Uncalibrated (110 - 25 R)"


@dataclass
class SpO2Cal:
    name: str
    a: float
    b: float = 25.0
    n: int = 0
    rmse: float = float("nan")         # in-sample error vs finger oximeter, %
    spo2_range: str = ""               # finger SpO2 span used, e.g. "96-98 %"
    r_range: str = ""
    created: str = ""
    note: str = ""

    def label(self):
        return self.name

    def describe(self):
        if self.name == UNCAL:
            return "Textbook SpO2 = 110 - 25 R, not calibrated for this sensor or the neck."
        s = f"SpO2 = {self.a:.2f} - {self.b:g} R, from {self.n} finger reading(s)"
        if self.spo2_range:
            s += f" at {self.spo2_range}"
        if self.rmse == self.rmse:
            s += f"; fit error (RMSE) {self.rmse:.1f} %"
        s += f". Reads 100 % or more whenever R < {(self.a - 100) / self.b:.2f}"
        return s + ". " + self.note


BUILTIN = SpO2Cal(UNCAL, 110.0, 25.0, note="")


def load() -> list[SpO2Cal]:
    cals = [BUILTIN]
    try:
        with open(LIB_PATH, encoding="utf-8") as f:
            for d in json.load(f):
                cals.append(SpO2Cal(**d))
    except (OSError, ValueError, TypeError):
        pass
    return cals


def save(cals: list[SpO2Cal]):
    data = [asdict(c) for c in cals if c.name != UNCAL]
    with open(LIB_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
