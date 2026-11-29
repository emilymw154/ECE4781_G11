// =============================================================================
//  ESP32_C3.ino  -  main sketch (ESP32-C3 bench-test build; pins in board_pins.h)
//
//  Neck-worn obstructive sleep apnea screening wearable (ECE 4781).
//  Reads an accelerometer, a PPG pulse sensor and the MAX30009 bioimpedance
//  front end, and streams everything to the Python GUI over Bluetooth LE.
//
//  Start here:  README.md (wiring, setup, safety)   config.h (settings)
//
//  File map
//    app.h             setup, main loop, commands, status packets
//    config.h          pins, defaults, MAX30009 frequency table
//    protocol.h        Bluetooth packet layout (mirrored in gui/protocol.py)
//    accel_mma8452.h   accelerometer driver
//    ppg.h             SEN0344 (default) or raw MAX30102 driver
//    max30009.h        MAX30009 register-level driver
//    bioz_engine.h     BioZ streaming, frequency sweep and calibration
//    motion.h          motion detector (threshold set on the Home tab)
//    scheduler.h       Demo / Use mode state machine
//    ble_link.h        Bluetooth LE server, batching, commands
//
//  Serial Monitor (115200 baud) accepts the same text commands as the GUI,
//  e.g. "STATUS", "MODE USE", "BUF 1000". Type HELP for the list.
// =============================================================================
#include "app.h"   // setup() and loop() live in app.h
