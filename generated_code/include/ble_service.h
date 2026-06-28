#ifndef BLE_SERVICE_H
#define BLE_SERVICE_H

#include <zephyr/kernel.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>

/* Custom ECG Service UUID: 00001234-0000-1000-8000-00805f9b34fb (example) */
#define BT_UUID_ECG_SERVICE_VAL \
    BT_UUID_128_ENCODE(0x00001234, 0x0000, 0x1000, 0x8000, 0x00805f9b34fb)
#define BT_UUID_ECG_SERVICE BT_UUID_DECLARE_128(BT_UUID_ECG_SERVICE_VAL)

/* ECG Data Characteristic UUID */
#define BT_UUID_ECG_DATA_VAL \
    BT_UUID_128_ENCODE(0x00001235, 0x0000, 0x1000, 0x8000, 0x00805f9b34fb)
#define BT_UUID_ECG_DATA BT_UUID_DECLARE_128(BT_UUID_ECG_DATA_VAL)

/* Heart Rate Characteristic UUID */
#define BT_UUID_ECG_HR_VAL \
    BT_UUID_128_ENCODE(0x00001236, 0x0000, 0x1000, 0x8000, 0x00805f9b34fb)
#define BT_UUID_ECG_HR BT_UUID_DECLARE_128(BT_UUID_ECG_HR_VAL)

/* Max ECG samples per BLE notification (MTU limited) */
#define ECG_BLE_PACKET_SAMPLES  10

/* ECG BLE packet structure */
typedef struct __packed {
    uint16_t sequence;
    int16_t samples[ECG_BLE_PACKET_SAMPLES];
} ecg_ble_packet_t;

/* Heart rate BLE packet */
typedef struct __packed {
    uint8_t flags;
    uint16_t heart_rate;    /* BPM * 10 for one decimal */
    uint16_t rr_interval;   /* ms */
} hr_ble_packet_t;

/**
 * @brief Initialize BLE stack and services
 * @return 0 on success
 */
int ble_service_init(void);

/**
 * @brief Start BLE advertising
 * @return 0 on success
 */
int ble_service_start_advertising(void);

/**
 * @brief Send ECG data notification
 * @param packet Pointer to ECG data packet
 * @return 0 on success
 */
int ble_service_notify_ecg(const ecg_ble_packet_t *packet);

/**
 * @brief Send heart rate notification
 * @param hr_bpm Heart rate in BPM
 * @param rr_ms RR interval in milliseconds
 * @return 0 on success
 */
int ble_service_notify_hr(float hr_bpm, uint16_t rr_ms);

/**
 * @brief Check if BLE is connected
 * @return true if connected
 */
bool ble_service_is_connected(void);

/**
 * @brief Check if ECG notifications are enabled
 * @return true if enabled
 */
bool ble_service_ecg_notify_enabled(void);

/**
 * @brief Check if HR notifications are enabled
 * @return true if enabled
 */
bool ble_service_hr_notify_enabled(void);

#endif /* BLE_SERVICE_H */