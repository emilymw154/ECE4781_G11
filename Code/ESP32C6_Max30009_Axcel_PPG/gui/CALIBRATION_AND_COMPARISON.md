# NeckBioZ PPG calibration and finger-reference comparison

## Calibration tab

The Calibration tab supports two workflows:

1. **Live pair:** enter the fingertip oximeter HR and SpO2 reading while the neck sensor is recording, choose an 8–30 s window (15 s by default), and save the pair.
2. **Recorded CSV:** select a NeckBioZ recording CSV containing `ppgraw` rows and the finger reference columns `Finger oximeter heartrate` and `finger oximeter spo2`. The GUI calculates neck HR and the raw ratio-of-ratios SpO2 estimate over the 15 seconds before each finger-reference timestamp.

The firmware's MAX30102 sample rate is 100 Hz (`MAX30102_SAMPLE_HZ` in `ESP32_C6_Demo/config.h`). The current CSV logs wall-clock timestamps to whole seconds, so retrospective pairing is approximate (up to roughly one second of timestamp quantization). For future data collections, log sample timestamps with millisecond precision and mark the exact time each finger reading is observed.

## SpO2 calibrations (dropdown on the Home tab)

Every SpO2 line is `SpO2 = A - B R`, with `R = (AC_red / DC_red) / (AC_IR / DC_IR)`.

* **Uncalibrated (110 - 25 R)** is the textbook line.
* **Make SpO₂ calibration** (Calibration tab) keeps `B = 25` and sets `A = median(SpO2_finger + 25 R)` over every paired reading in the table (one is enough, no SpO2 range needed; the median ignores a single glitched window). R depends strongly on sensor placement and contact, so a calibration only holds for the placement it was made in: it reads 100 % whenever `R < (A - 100)/25`, and the Home SpO2 tile turns orange with a `*` when that happens. You name it; it is saved to `gui/spo2_calibrations.json` and added to the Home dropdown and selected.
* The dropdown choice applies to every tab except Calibration (which always shows raw), and SpO2 values already in memory are re-computed when you switch. **Save settings** remembers the choice; **Remove** deletes a calibration.

### Emily neck 2026-12-01 (n=11)

From `ppg_finger_comparison_Emily_1.csv` (finger SpO2 96–98 %, R 1.45–1.91; R values re-checked against `recording_20261201_125434.csv`, within about 1 %):

* Fixed slope: `SpO2 = 138.12 - 25 R`, RMSE 4.5 %, worst point 7.6 %.
* A free straight-line fit gives `SpO2 = 94.4 + 1.27 R`. The slope has the wrong sign (higher R must mean lower SpO2) and it predicts about 96.5 % whatever R is, so it was not used.
* R jumped from about 1.5 (12:58–12:59) to about 1.85 (13:00 on) while finger SpO2 stayed 96–98 %. That is a contact/placement change, not oxygen, and it is the main source of the 4.5 % error. A calibration from one stable placement will be tighter.

This corrects the constant offset at the measured SpO2 level; the slope is not calibrated, so errors at lower SpO2 are unknown. Research estimate only. Do not induce desaturation to obtain a wider range.

## Supplied recording analysis

`PPG_finger_comparison.csv` contains the timestamp-aligned results for the 11 reference entries in `recording_20261130_234955.csv`. It uses 15-second trailing windows and the firmware's configured 100 Hz rate. The source reference SpO2 values span only 97–98%, so no meaningful SpO2 calibration model can be fit from this recording.

Metrics are descriptive for this single recording only. They are not clinical performance claims.
