# NeckBioZ signal-processing and data-flow diagram

```mermaid
flowchart TD
    A[Wearable sensors] --> B[ESP32-C6 acquisition]
    A1[MAX30102 red + IR FIFO] --> B
    A2[MAX30009 BioZ I/Q] --> B
    A3[MMA8452Q X/Y/Z] --> B
    B --> C[BLE packets + timestamps]
    C --> D[Python BLE worker]
    D --> E[Protocol decode]
    E --> F[DataStore: timestamp, gap handling, raw CSV]
    F --> G1[Raw tab: raw X/Y/Z, I/Q, red/IR, motion]
    F --> G2[1 Hz computed processing]
    G2 --> H1[BioZ: ADC counts to ohms]
    H1 --> H2[Calibration coefficients: offset, gain, phase]
    H2 --> H3[Resistance, reactance, magnitude, phase]
    G2 --> I1[PPG: raw red/IR windows]
    I1 --> I2[AC/DC extraction + ratio-of-ratios]
    I2 --> I3[Preliminary HR + SpO2 estimates]
    G2 --> J1[Accelerometer gravity + dynamic motion]
    J1 --> J2[Posture classification + motion RMS]
    H3 --> K[Computed / compensated displays]
    I3 --> K
    J2 --> K
    K --> L[Home dashboard + offline analysis]
```

## What each calculation means

- **Bioimpedance:** the firmware sends demodulated in-phase (I) and quadrature (Q) ADC samples. The GUI converts counts to ohms using the configured current, gain, and reference voltage. When a valid calibration exists, it subtracts I/Q offsets and applies gain/phase correction, then calculates resistance `R`, reactance `X`, magnitude `|Z| = sqrt(R^2 + X^2)`, and phase `atan2(X,R)`.
- **PPG heart rate:** red and IR raw counts are retained. The current GUI processing derives pulse timing from the IR waveform; HR is based on the interval between detected pulse peaks. This is a preliminary algorithm and is sensitive to contact pressure, motion, perfusion, and waveform quality.
- **PPG SpO2:** the current estimate uses `ratio = (AC_red/DC_red) / (AC_IR/DC_IR)` followed by an empirical conversion `SpO2 = 110 - 25*ratio`. This is not a MAX30102 manufacturer calibration curve and is not validated for the neck site. Do not use the number for medical decisions.
- **Accelerometer posture:** low-frequency gravity components are normalized; the configured body-up axis determines upright tilt. When lying, the dominant front or left axis distinguishes supine/prone or right/left side. Dynamic acceleration after gravity removal feeds motion RMS.
- **Respiration / events:** breathing-related variation is estimated from available BioZ and/or accelerometer channels; event logic operates on these proxies and is a research screening feature, not a diagnostic apnea measurement.

## Interpretation of the initial finger-versus-neck comparison

The five paired rows visible in the supplied table have HR differences (neck MAX30102 minus finger reference) of -1, -13, -3, -15, and +1 bpm, with a mean difference of -6.2 bpm. The five paired SpO2 differences are -34, -46, +4, -14, and -11 percentage points, with a mean difference of -20.2 points. These are descriptive only: the sample is tiny, repeated readings from the same people are not independent, and the neck optical site may have different perfusion/contact characteristics. Do not fit a universal offset from these values.

For a useful comparison study, collect synchronized stable readings, record sensor contact/placement and motion, repeat across multiple sessions and participants, and report paired bias and spread (for example mean error and limits of agreement). A fingertip device is a comparator, not a ground-truth calibration standard for neck SpO2.
