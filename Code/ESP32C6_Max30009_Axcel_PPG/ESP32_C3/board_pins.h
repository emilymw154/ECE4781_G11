// =============================================================================
//  board_pins.h  -  ESP32_C3: bench-test build for the Seeed XIAO ESP32-C3
//
//  Same firmware as ESP32_C6_Demo; only these pins differ. Use it to test
//  Bluetooth and the GUI on the bench, no sensors needed. Sensors that are not wired are reported as
//  "NOT FOUND" and everything else keeps running.
//
//  Arduino IDE board: Tools > Board > esp32 > "XIAO_ESP32C3"
//  Also set Tools > USB CDC On Boot > Enabled so the Serial Monitor works.
//
//  Pins are the XIAO's own I2C / SPI pins (Seeed variant file pins_arduino.h):
//    XIAO label   GPIO   use
//    D4           6      I2C SDA
//    D5           7      I2C SCL
//    D8           8      SPI SCK   -> MAX30009 SCLK (EV kit J1 pin 11)
//    D10          10     SPI MOSI  -> MAX30009 SDI  (EV kit J1 pin 12)
//    D9           9      SPI MISO  <- MAX30009 SDO  (EV kit J1 pin 13, through TXB0104)
//    D3           5      chip select -> MAX30009 CSB (EV kit J2 pin 8)
//
//  Caution: GPIO 8 and 9 are ESP32-C3 "strapping" pins (read at reset to pick
//  the boot mode). If the board ever starts in download mode with the
//  MAX30009 wired, unplug the D9 (MISO) wire, press reset, then plug it back.
//  The XIAO ESP32-C3 has no user LED, so PIN_LED points at a spare pin.
// =============================================================================
#pragma once
#define BOARD_NAME     "ESP32_C3"
#define PIN_I2C_SDA    6
#define PIN_I2C_SCL    7
#define PIN_SPI_SCK    8
#define PIN_SPI_MOSI   10
#define PIN_SPI_MISO   9
#define PIN_BIOZ_CS    5
#define PIN_LED        4     // D2: optional LED + 330 Ohm resistor to GND
