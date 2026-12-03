// =============================================================================
//  board_pins.h  -  ESP32_C6_Demo: DFRobot Beetle ESP32-C6 (the real wearable)
//
//  All pin numbers live here. (The old ESP32_C3 bench sketch, which differed
//  only in this file, was removed on 2026-12-02.)
//  Arduino IDE board: Tools > Board > esp32 > "DFRobot Beetle ESP32-C6"
// =============================================================================
#pragma once
#define BOARD_NAME     "ESP32_C6_Demo"
#define PIN_I2C_SDA    19
#define PIN_I2C_SCL    20
#define PIN_SPI_SCK    23    // -> MAX30009 SCLK  (EV kit J1 pin 11), direct wire
#define PIN_SPI_MOSI   22    // -> MAX30009 SDI   (EV kit J1 pin 12), direct wire
#define PIN_SPI_MISO   21    // <- MAX30009 SDO   (EV kit J1 pin 13), through TXB0104
#define PIN_BIOZ_CS    7     // -> MAX30009 CSB   (EV kit J2 pin 8),  direct wire
#define PIN_LED        15    // on-board blue LED
