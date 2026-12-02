"""Experimental MAX30102 neck-PPG comparison and calibration workspace.

This is a research/demo aid, not a medical device or validated SpO2 algorithm.
"""
from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta

import numpy as np
from PyQt5 import QtWidgets

import processing as P
from equations import beside
from plots import make_plot, curve, C

PPG_FS_HZ = 100.0  # ESP32_C6_Demo/config.h: MAX30102_SAMPLE_HZ


class CalibrationTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.store = app.store
        self.rows = []
        self.model = None  # (A, -25): offset-calibrated SpO2 = A - 25 R
        root = QtWidgets.QVBoxLayout(self)

        note = QtWidgets.QLabel(
            "Experimental neck-PPG comparison. Enter a simultaneous fingertip reading to save a live pair, "
            "or load a recording CSV to calculate neck HR / ratio-of-ratios SpO₂ at each finger-reference "
            "timestamp. Estimates are research-only and are not clinically validated."
        )
        note.setWordWrap(True)
        note.setStyleSheet("background:#fff4df;padding:8px;border:1px solid #e3c98d;")
        root.addWidget(note)

        # Two rows (reference inputs, then actions) instead of one long row: a
        # single row of 11 widgets was ~1540 px wide and, because a tab widget
        # is as wide as its widest page, forced the whole window past a laptop
        # screen's width.
        inputs = QtWidgets.QHBoxLayout()
        actions = QtWidgets.QHBoxLayout()
        root.addLayout(inputs)
        root.addLayout(actions)
        inputs.addWidget(QtWidgets.QLabel("Reference HR (BPM)"))
        self.hr = QtWidgets.QDoubleSpinBox(); self.hr.setRange(0, 250); self.hr.setDecimals(0); self.hr.setValue(70)
        inputs.addWidget(self.hr)
        inputs.addWidget(QtWidgets.QLabel("Reference SpO₂ (%)"))
        self.spo = QtWidgets.QDoubleSpinBox(); self.spo.setRange(50, 100); self.spo.setDecimals(1); self.spo.setValue(98)
        inputs.addWidget(self.spo)
        inputs.addWidget(QtWidgets.QLabel("Window (s)"))
        self.win = QtWidgets.QSpinBox(); self.win.setRange(8, 30); self.win.setValue(15)
        inputs.addWidget(self.win)
        inputs.addStretch(1)
        self.save = QtWidgets.QPushButton("Save live paired reading"); self.save.clicked.connect(self.add_pair)
        self.load = QtWidgets.QPushButton("Analyze recording CSV…"); self.load.clicked.connect(self.analyze_recording)
        self.export = QtWidgets.QPushButton("Export comparison CSV…"); self.export.clicked.connect(self.export_csv)
        self.app = app
        self.fit = QtWidgets.QPushButton("Make SpO₂ calibration"); self.fit.clicked.connect(self.fit_model)
        self.fit.setToolTip("Uses every paired reading in the table (one is enough). Keeps the slope 25 and "
                            "sets the intercept A so the neck SpO₂ matches the finger oximeter on average. "
                            "The new calibration is added to the SpO₂ dropdown in the left sidebar and selected.")
        for b in (self.save, self.load, self.export, self.fit):
            actions.addWidget(b)
        actions.addStretch(1)

        self.status = QtWidgets.QLabel("Waiting for raw red/IR PPG samples")
        root.addWidget(self.status)
        self.plot = make_plot("Live raw PPG — red and infrared", "ADC counts")
        self.cr = curve(self.plot, C['red'], 'Red')
        self.ci = curve(self.plot, C['ir'], 'IR')
        self.plot.setMinimumHeight(140)
        root.addWidget(beside(self.plot, "cal_ppg"))

        self.table = QtWidgets.QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels([
            "Timestamp", "Finger HR", "Neck HR", "HR error", "Finger SpO₂",
            "Neck SpO₂ raw", "Neck SpO₂ cal*", "Ratio R", "Samples", "Quality"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        root.addWidget(self.table, 1)
        self.summary = QtWidgets.QLabel("Comparison summary: no paired readings loaded.")
        root.addWidget(self.summary)
        self.model_label = QtWidgets.QLabel(
            "This tab always shows the raw (uncalibrated) SpO₂. Save one or more paired readings, then press "
            "Make SpO₂ calibration; the result is added to the SpO₂ dropdown in the left sidebar."
        )
        self.model_label.setWordWrap(True)
        root.addWidget(self.model_label)

    @staticmethod
    def _ratio(red, ir, fs):
        red_ac = P.butter_filter(red, fs, 0.7, 3.5)
        ir_ac = P.butter_filter(ir, fs, 0.7, 3.5)
        red_dc = float(np.mean(red)); ir_dc = float(np.mean(ir))
        if abs(red_dc) < 1e-9 or abs(ir_dc) < 1e-9:
            return float('nan')
        return float((np.std(red_ac) / abs(red_dc)) / (np.std(ir_ac) / abs(ir_dc) + 1e-12))

    def _calculate(self, red, ir, fs):
        if len(red) < int(fs * 8) or len(ir) != len(red):
            return float('nan'), float('nan'), float('nan'), 0.0
        hr, spo2 = P.ppg_hr_spo2(red, ir, fs)          # raw column: always the uncalibrated 110 - 25 R
        ratio = self._ratio(red, ir, fs)
        # Simple pulsatile fraction indicator, not a validated SQI.
        ir_ac = P.butter_filter(ir, fs, 0.7, 3.5)
        quality = float(np.std(ir_ac) / (np.std(ir) + 1e-12))
        return hr, spo2, ratio, quality

    def _window(self):
        rng = self.store.ppg.t_range()
        if rng is None:
            return None
        end = rng[1]
        tt, rr, ii = self.store.ppg.cols('t', 'red', 'ir', since=end - self.win.value())
        if len(tt) < int(PPG_FS_HZ * 8) or tt[-1] - tt[0] < 7.5:
            return None
        hr, spo2, ratio, quality = self._calculate(rr, ii, PPG_FS_HZ)
        return end, hr, spo2, ratio, len(tt), quality, rr, ii, tt

    def refresh(self):
        d = self._window()
        if d is None:
            return
        end, hr, sp, ratio, n, quality, red, ir, tt = d
        self.cr.setData(tt, red)
        self.ci.setData(tt, ir)
        self.status.setText(
            f"Latest {self.win.value()} s window: HR {hr:.1f} BPM | raw SpO₂ {sp:.1f}% | "
            f"R {ratio:.4f} | {n} samples | pulse fraction {quality:.3f}"
        )

    def add_pair(self):
        d = self._window()
        if d is None:
            QtWidgets.QMessageBox.warning(self, "Insufficient PPG", "Need at least 8 seconds of recent red/IR samples before saving.")
            return
        end, hr, sp, ratio, n, quality, *_ = d
        ref_hr, ref_sp = float(self.hr.value()), float(self.spo.value())
        row = {
            'timestamp': datetime.fromtimestamp(end).isoformat(sep=' ', timespec='seconds'),
            'finger_hr': ref_hr, 'neck_hr': hr,
            'hr_error': hr - ref_hr if np.isfinite(hr) else np.nan,
            'finger_spo2': ref_sp, 'neck_spo2_raw': sp,
            'neck_spo2_cal': self.model[0] + self.model[1] * ratio if self.model and np.isfinite(ratio) else np.nan,
            'ratio_r': ratio, 'samples': n, 'quality': quality,
        }
        self.rows.append(row)
        self._append_row(row)
        self._update_summary()
        self.status.setText("Saved live paired reading. Keep the neck sensor placement and finger measurement simultaneous.")

    def analyze_recording(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select NeckBioZ recording CSV", self.store.record_folder, "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, newline='', encoding='utf-8-sig') as f:
                records = list(csv.DictReader(line for line in f if not line.startswith('#')))
            ppg = []
            refs = []
            for row in records:
                date_s, time_s = row.get('date', ''), row.get('time', '')
                stamp = None
                for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%m/%d/%Y %H:%M:%S.%f', '%m/%d/%Y %H:%M:%S'):
                    try:
                        stamp = datetime.strptime(date_s + ' ' + time_s, fmt)
                        break
                    except ValueError:
                        pass
                if stamp is None:
                    continue
                if row.get('row_type') == 'ppgraw' and row.get('ppg_red') and row.get('ppg_ir'):
                    try:
                        ppg.append((stamp, float(row['ppg_red']), float(row['ppg_ir'])))
                    except (ValueError, TypeError):
                        pass
                # These are the column names in the supplied recording; aliases allow future logs.
                h = row.get('Finger oximeter heartrate') or row.get('finger_hr') or row.get('finger_hr_bpm')
                s = row.get('finger oximeter spo2') or row.get('finger_spo2') or row.get('finger_spo2_pct')
                try:
                    if h not in (None, '') or s not in (None, ''):
                        refs.append((stamp, float(h) if h not in (None, '') else np.nan,
                                     float(s) if s not in (None, '') else np.nan))
                except (ValueError, TypeError):
                    continue
            ppg.sort(key=lambda z: z[0])
            if not ppg or not refs:
                raise ValueError("No raw PPG samples or finger-reference columns were found in this CSV.")
            imported = []
            for stamp, finger_hr, finger_sp in refs:
                # CSV stores whole-second timestamps. This selects the trailing window; actual alignment
                # uncertainty is up to about one second because sub-second sample times were not logged.
                start = stamp - timedelta(seconds=15)
                samples = [x for x in ppg if start < x[0] <= stamp]
                red = np.asarray([x[1] for x in samples], dtype=float)
                ir = np.asarray([x[2] for x in samples], dtype=float)
                hr, sp, ratio, quality = self._calculate(red, ir, PPG_FS_HZ)
                if len(samples) < int(PPG_FS_HZ * 8):
                    hr = sp = ratio = np.nan
                row = {
                    'timestamp': stamp.isoformat(sep=' ', timespec='seconds'),
                    'finger_hr': finger_hr, 'neck_hr': hr,
                    'hr_error': hr - finger_hr if np.isfinite(hr) and np.isfinite(finger_hr) else np.nan,
                    'finger_spo2': finger_sp, 'neck_spo2_raw': sp,
                    'neck_spo2_cal': self.model[0] + self.model[1] * ratio if self.model and np.isfinite(ratio) else np.nan,
                    'ratio_r': ratio, 'samples': len(samples), 'quality': quality,
                }
                imported.append(row)
            self.rows.extend(imported)
            for row in imported:
                self._append_row(row)
            self._update_summary()
            self.status.setText(
                f"Loaded {len(imported)} finger-reference timestamps from {os.path.basename(path)}. "
                "Comparison uses the preceding 15 s of PPG before each finger reading."
            )
            QtWidgets.QMessageBox.information(
                self, "Recording analyzed",
                f"Calculated {len(imported)} paired comparisons using 15-second trailing PPG windows.\n\n"
                "Pairing is only as exact as the time each finger reading was logged."
            )
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Could not analyze recording", str(exc))

    def _append_row(self, row):
        k = self.table.rowCount(); self.table.insertRow(k)
        keys = ['timestamp', 'finger_hr', 'neck_hr', 'hr_error', 'finger_spo2', 'neck_spo2_raw', 'neck_spo2_cal', 'ratio_r', 'samples', 'quality']
        for j, key in enumerate(keys):
            value = row.get(key)
            text = '--' if value is None or (isinstance(value, (float, np.floating)) and not np.isfinite(value)) else (str(value) if j == 0 else f'{value:.2f}' if isinstance(value, (float, np.floating, int)) else str(value))
            self.table.setItem(k, j, QtWidgets.QTableWidgetItem(text))

    def _update_summary(self):
        hr_err = np.asarray([r['hr_error'] for r in self.rows], dtype=float)
        sp_err = np.asarray([r['neck_spo2_raw'] - r['finger_spo2'] for r in self.rows
                             if np.isfinite(r['neck_spo2_raw']) and np.isfinite(r['finger_spo2'])], dtype=float)
        hr_err = hr_err[np.isfinite(hr_err)]
        hr_txt = f"HR MAE {np.mean(np.abs(hr_err)):.2f} BPM; bias {np.mean(hr_err):+.2f} BPM" if len(hr_err) else "HR metrics unavailable"
        sp_txt = f"raw SpO₂ MAE {np.mean(np.abs(sp_err)):.2f} percentage points; bias {np.mean(sp_err):+.2f}" if len(sp_err) else "SpO₂ metrics unavailable"
        self.summary.setText(f"{len(self.rows)} paired rows | {hr_txt} | {sp_txt}")

    def fit_model(self):
        """New named calibration: SpO2 = A - 25 R, A = median(finger + 25 R).
        Needs one or more paired readings; no SpO2 range is required."""
        import spo2_cal
        valid = [r for r in self.rows if np.isfinite(r['ratio_r']) and np.isfinite(r['finger_spo2'])]
        if not valid:
            QtWidgets.QMessageBox.warning(self, "No paired readings",
                                          "Save a live paired reading or analyze a recording first.")
            return
        R = np.array([r['ratio_r'] for r in valid]); S = np.array([r['finger_spo2'] for r in valid])
        a = P.spo2_offset_calibration(R, S)
        rmse = float(np.sqrt(np.mean((S - (a - P.SPO2_B * R)) ** 2)))
        default = f"Calibration {datetime.now():%Y-%m-%d %H:%M} (n={len(valid)})"
        name, ok = QtWidgets.QInputDialog.getText(self, "Name this calibration", "Name:", text=default)
        if not ok or not name.strip():
            return
        cal = spo2_cal.SpO2Cal(name=name.strip(), a=round(a, 3), b=P.SPO2_B, n=len(valid), rmse=round(rmse, 2),
                               spo2_range=f"{S.min():g}-{S.max():g} %", r_range=f"{R.min():.2f}-{R.max():.2f}",
                               created=f"{datetime.now():%Y-%m-%d %H:%M}", note="Fixed slope 25, fitted intercept.")
        self.show_model(a)
        self.app.sidebar.add_calibration(cal)
        self.model_label.setText(
            f"Added '{cal.name}': SpO₂ = {a:.2f} − 25 × R (n={len(valid)}, fit error {rmse:.1f} %). It is now "
            "selected in the sidebar's SpO₂ dropdown and used on every tab except this one. The slope is not "
            "calibrated; this corrects the constant offset near the measured SpO₂. "
            f"It reads 100 % whenever R < {(a - 100) / P.SPO2_B:.2f}, so it only holds while the sensor stays "
            "where it was during these readings; recalibrate after moving it.")

    def show_model(self, a):
        """Fill this tab's 'Neck SpO2 cal*' column with SpO2 = a - 25 R."""
        self.model = (float(a), -P.SPO2_B)
        for k, row in enumerate(self.rows):
            ratio = row['ratio_r']
            row['neck_spo2_cal'] = a - P.SPO2_B * ratio if np.isfinite(ratio) else np.nan
            v = row['neck_spo2_cal']
            self.table.setItem(k, 6, QtWidgets.QTableWidgetItem('--' if not np.isfinite(v) else f'{v:.2f}'))

    def export_csv(self):
        if not self.rows:
            QtWidgets.QMessageBox.information(self, "No readings", "Load a recording or save at least one paired reading first.")
            return
        default = os.path.join(self.store.record_folder, 'ppg_finger_comparison.csv')
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export paired PPG comparison", default, "CSV (*.csv)")
        if not path:
            return
        with open(path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=list(self.rows[0]))
            writer.writeheader(); writer.writerows(self.rows)
        QtWidgets.QMessageBox.information(self, "Exported", f"Saved {len(self.rows)} paired readings to {path}")
