#ifndef ADS1292R_H
#define ADS1292R_H

#include <zephyr/kernel.h>
#include <zephyr/device.h>

/* ADS1292R SPI Commands */
#define ADS1292R_CMD_WAKEUP     0x02
#define ADS1292R_CMD_STANDBY    0x04
#define ADS1292R_CMD_RESET      0x06
#define ADS1292R_CMD_START      0x08
#define ADS1292R_CMD_STOP       0x0A
#define ADS1292R_CMD_OFFSETCAL  0x1A
#define ADS1292R_CMD_RDATAC     0x10
#define ADS1292R_CMD_SDATAC     0x11
#define ADS1292R_CMD_RDATA      0x12
#define ADS1292R_CMD_RREG       0x20
#define ADS1292R_CMD_WREG       0x40

/* ADS1292R Register Addresses */
#define ADS1292R_REG_ID         0x00
#define ADS1292R_REG_CONFIG1    0x01
#define ADS1292R_REG_CONFIG2    0x02
#define ADS1292R_REG_LOFF       0x03
#define ADS1292R_REG_CH1SET     0x04
#define ADS1292R_REG_CH2SET     0x05
#define ADS1292R_REG_RLD_SENS   0x06
#define ADS1292R_REG_LOFF_SENS  0x07
#define ADS1292R_REG_LOFF_STAT  0x08
#define ADS1292R_REG_RESP1      0x09
#define ADS1292R_REG_RESP2      0x0A
#define ADS1292R_REG_GPIO       0x0B

/* Configuration values */
#define ADS1292R_CONFIG1_250SPS     0x01  /* 250 SPS */
#define ADS1292R_CONFIG2_INT_TEST   0xA0  /* Internal reference, test signal disabled */
#define ADS1292R_CONFIG2_DEFAULT    0xE0  /* Internal ref enabled, PDB_REFBUF=1 */
#define ADS1292R_CH_GAIN_6          0x60  /* Gain 6, normal input */
#define ADS1292R_CH_GAIN_12         0x70  /* Gain 12, normal input */
#define ADS1292R_CH_POWER_DOWN      0x81  /* Channel power down */

/* GPIO pins */
#define ADS1292R_DRDY_PIN       30  /* P0.30 - Data Ready (active low) */
#define ADS1292R_RESET_PIN      31  /* P0.31 - Reset (active low) */
#define ADS1292R_START_PIN      25  /* P0.25 - Start conversion */

/* Data callback type */
typedef void (*ads1292r_data_callback_t)(int32_t ch1_data, int32_t ch2_data);

/**
 * @brief Initialize the ADS1292R
 * @return 0 on success, negative errno on failure
 */
int ads1292r_init(void);

/**
 * @brief Configure ADS1292R for ECG acquisition
 * @return 0 on success, negative errno on failure
 */
int ads1292r_configure_ecg(void);

/**
 * @brief Start continuous data acquisition
 * @param callback Function called when new data is available
 * @return 0 on success, negative errno on failure
 */
int ads1292r_start_acquisition(ads1292r_data_callback_t callback);

/**
 * @brief Stop data acquisition
 * @return 0 on success, negative errno on failure
 */
int ads1292r_stop_acquisition(void);

/**
 * @brief Read a register
 * @param reg Register address
 * @param val Pointer to store value
 * @return 0 on success, negative errno on failure
 */
int ads1292r_read_reg(uint8_t reg, uint8_t *val);

/**
 * @brief Write a register
 * @param reg Register address
 * @param val Value to write
 * @return 0 on success, negative errno on failure
 */
int ads1292r_write_reg(uint8_t reg, uint8_t val);

/**
 * @brief Put ADS1292R into standby for power saving
 */
int ads1292r_standby(void);

/**
 * @brief Wake up ADS1292R from standby
 */
int ads1292r_wakeup(void);

#endif /* ADS1292R_H */