# ECE4781_G11

Project BioZ + PPG + Accel: **NeckBioZ**, a neck-worn wearable for sleep apnea
screening (ECE 4781). It measures neck bioimpedance (BioZ: how strongly tissue
opposes a tiny AC current, which changes with breathing and fluid), motion and
sleep position (accelerometer), and heart rate and SpO2 (PPG). It streams
everything over Bluetooth LE to a Python GUI on a PC.

## Status

- **Firmware** for the Beetle ESP32-C6 (the wearable) and a XIAO ESP32-C3
  (bench-test build) compiles on ESP32 Arduino cores 3.3.x and 4.0.x.
- **GUI** tested end to end against its built-in simulator on Windows.
- **Bluetooth link** tested with a bare XIAO ESP32-C3 (no sensors wired): it
  connects, sends status and takes settings from the GUI.
- **No sensor has been tested on real hardware yet** (MAX30009, MMA8452Q and
  SEN0344 together on the ESP32).
- **Custom MAX30009 PCB** (KiCad, Rev 1) is in progress; until it is built,
  the MAX30009 evaluation kit is used.

## Start here

**[Code/ESP32C6_Max30009_Axcel_PPG/README.md](Code/ESP32C6_Max30009_Axcel_PPG/README.md)**
covers the safety notes, quick start (upload, run the GUI, connect), the pin
map for every device, MAX30009 register settings, the CSV format, the
processing methods and the change log.

## What is in this repository

### Code

| Path | What it is | State |
|---|---|---|
| [`Code/ESP32C6_Max30009_Axcel_PPG/`](Code/ESP32C6_Max30009_Axcel_PPG/) | **NeckBioZ firmware + GUI.** `ESP32_C6_Demo/` (Beetle ESP32-C6 sketch), `ESP32_C3/` (same firmware, XIAO ESP32-C3 pins), `gui/` (Python PyQt5 GUI: live tabs, CSV recording, offline processing, simulator) | **Current** |
| [`Code/BioWearable/`](Code/BioWearable/) | Earlier Beetle ESP32-C6 sketch that shows live graphs on a Wi-Fi web page served by the board (MMA8452Q + SEN0344 working, MAX30009 staged). Its own notes: [`README_CODE.md`](Code/BioWearable/README_CODE.md). `BioWearable.zip` is a zipped copy of the same sketch | Older / reference |

### Hardware design (KiCad)

| Path | What it is |
|---|---|
| [`KiCAD/ECE4781_MAX30009_Board/`](KiCAD/ECE4781_MAX30009_Board/) | Custom MAX30009 board (Rev 1): schematic (`.kicad_sch`), layout (`.kicad_pcb`), project files. The `_restore_backup_*` folder is a KiCad auto-backup of the schematic |
| [`KiCAD/MAX30009ENA_T/`](KiCAD/MAX30009ENA_T/) | Downloaded MAX30009 symbol, footprints and 3D models (`.stl`) for KiCad, with the vendor's import guides |

### Datasheets and reference documents (repository root)

| File | What it is |
|---|---|
| `max30009.pdf` | MAX30009 bioimpedance analog front-end datasheet |
| `max30009evkit-evk-rev2.pdf` | MAX30009 evaluation kit user guide and schematic |
| `MMA8452Q.pdf` | MMA8452Q 3-axis accelerometer datasheet |
| `SEN0344_fermion-max30102-heart-rate-and-oximeter-sensor_datasheet_ V2.0.pdf` | DFRobot SEN0344 (MAX30102) heart rate and SpO2 sensor datasheet |
| `Beetle ESP32-C6 Microcontroller Wiki - DFRobot.pdf` | Beetle ESP32-C6 board pinout and setup (saved DFRobot wiki page) |
| `ECE4781_Proposal_Final.docx` | Project proposal |

### Other folders

| Path | What it is |
|---|---|
| [`GUI anolog device MAX30009/`](GUI%20anolog%20device%20MAX30009/) | Analog Devices' MAX30009 evaluation kit GUI installer (`MAX30009GUISetupV102.exe`, and the same in `.zip`) and a register export from that GUI (`MAX30009-register_data_*.csv`) |
| [`Pics/`](Pics/) | `BioMUX_settings.png` (MAX30009 EV kit electrode mux settings, used in the wiring guide) and `Ver1.pdf` |

## Branches

- `main`: shared project files.
- `neckbioz-firmware-gui`: adds the NeckBioZ firmware and GUI in
  `Code/ESP32C6_Max30009_Axcel_PPG/` and this README.
- Teammates work on their own branches (for example `Erin_PPG`).

## Notes for the team

- Recordings from the GUI are saved in `Code/ESP32C6_Max30009_Axcel_PPG/recordings/`
  and are **not** committed (see that folder's `.gitignore`).
- KiCad lock files (`~*.lck`) in `KiCAD/ECE4781_MAX30009_Board/` are created
  while a project is open in KiCad. If KiCad says the file is already open
  and nobody has it open, delete the `.lck` files.
- Large binaries (installers, datasheets) are stored directly in git, so the
  checked-out files total about 28 MB.
