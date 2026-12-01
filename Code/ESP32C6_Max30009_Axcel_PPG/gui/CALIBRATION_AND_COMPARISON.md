# NeckBioZ PPG calibration and finger-reference comparison

## Calibration tab

The Calibration tab supports two workflows:

1. **Live pair:** enter the fingertip oximeter HR and SpO2 reading while the neck sensor is recording, choose an 8–30 s window (15 s by default), and save the pair.
2. **Recorded CSV:** select a NeckBioZ recording CSV containing `ppgraw` rows and the finger reference columns `Finger oximeter heartrate` and `finger oximeter spo2`. The GUI calculates neck HR and the raw ratio-of-ratios SpO2 estimate over the 15 seconds before each finger-reference timestamp.

The firmware's MAX30102 sample rate is 100 Hz (`MAX30102_SAMPLE_HZ` in `ESP32_C6_Demo/config.h`). The current CSV logs wall-clock timestamps to whole seconds, so retrospective pairing is approximate (up to roughly one second of timestamp quantization). For future data collections, log sample timestamps with millisecond precision and mark the exact time each finger reading is observed.

## SpO2 calibration (offset only)

The raw algorithm uses

`R = (AC_red / DC_red) / (AC_IR / DC_IR)`,   `SpO2 = A - 25 R`

with the textbook intercept `A = 110` until calibrated. **Calibrate SpO₂ offset** keeps the slope at 25 and sets

`A = mean(SpO2_finger + 25 R)`

over every paired reading in the table. One paired reading is enough and no range of SpO2 values is needed, so it works at normal resting SpO2 (e.g. 97–98 %). The new A is applied to the live SpO2 immediately; press **Save settings** to keep it for the next launch, **Reset to uncalibrated** to go back to 110.

This removes the constant bias of this sensor and neck placement near the SpO2 level that was measured. It does not calibrate the slope, so errors at lower SpO2 remain unknown. Treat neck SpO2 as an uncalibrated research estimate. Do not induce desaturation to obtain a wider range.

## Supplied recording analysis

`PPG_finger_comparison.csv` contains the timestamp-aligned results for the 11 reference entries in `recording_20261130_234955.csv`. It uses 15-second trailing windows and the firmware's configured 100 Hz rate. The source reference SpO2 values span only 97–98%, so no meaningful SpO2 calibration model can be fit from this recording.

Metrics are descriptive for this single recording only. They are not clinical performance claims.
