# NeckBioZ PPG calibration and finger-reference comparison

## Calibration tab

The Calibration tab supports two workflows:

1. **Live pair:** enter the fingertip oximeter HR and SpO2 reading while the neck sensor is recording, choose an 8–30 s window (15 s by default), and save the pair.
2. **Recorded CSV:** select a NeckBioZ recording CSV containing `ppgraw` rows and the finger reference columns `Finger oximeter heartrate` and `finger oximeter spo2`. The GUI calculates neck HR and the raw ratio-of-ratios SpO2 estimate over the 15 seconds before each finger-reference timestamp.

The firmware's MAX30102 sample rate is 100 Hz (`MAX30102_SAMPLE_HZ` in `ESP32_C6_Demo/config.h`). The current CSV logs wall-clock timestamps to whole seconds, so retrospective pairing is approximate (up to roughly one second of timestamp quantization). For future data collections, log sample timestamps with millisecond precision and mark the exact time each finger reading is observed.

## SpO2 calibration limitations

The current raw algorithm uses

`R = (AC_red / DC_red) / (AC_IR / DC_IR)`

and the provisional empirical mapping `SpO2 = 110 - 25R`. This mapping is not calibrated for this MAX30102 placement at the neck and must be treated as an uncalibrated research estimate. The GUI blocks a linear experimental fit unless there are at least 10 paired points spanning at least 4 percentage points of reference SpO2. This is a conservative usability guard, not a clinical validation criterion. Do not induce desaturation to obtain a wider range. Any broader-range calibration requires an approved, supervised protocol and independent validation.

## Supplied recording analysis

`PPG_finger_comparison.csv` contains the timestamp-aligned results for the 11 reference entries in `recording_20261130_234955.csv`. It uses 15-second trailing windows and the firmware's configured 100 Hz rate. The source reference SpO2 values span only 97–98%, so no meaningful SpO2 calibration model can be fit from this recording.

Metrics are descriptive for this single recording only. They are not clinical performance claims.
