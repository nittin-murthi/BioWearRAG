#ifndef SIGNAL_PROCESSING_H
#define SIGNAL_PROCESSING_H

#include <zephyr/kernel.h>
#include <stdbool.h>

/* Sampling rate */
#define ECG_SAMPLE_RATE     250

/* Filter parameters */
#define BANDPASS_LOW_HZ     0.05f
#define BANDPASS_HIGH_HZ    40.0f
#define NOTCH_FREQ_HZ      50.0f
#define NOTCH_BW_HZ        2.0f   /* Notch bandwidth */

/* Pan-Tompkins parameters */
#define PT_INTEGRATION_WINDOW   30  /* ~120ms at 250Hz */
#define PT_REFRACTORY_SAMPLES   50  /* ~200ms refractory period */
#define PT_MIN_RR_SAMPLES       75  /* ~300ms minimum RR (200 bpm max) */
#define PT_MAX_RR_SAMPLES       500 /* ~2000ms maximum RR (30 bpm min) */

/* Heart rate buffer */
#define HR_RR_BUFFER_SIZE   8

/* Second-order section (biquad) filter structure */
typedef struct {
    float b0, b1, b2;
    float a1, a2;
    float x1, x2;  /* input delay */
    float y1, y2;  /* output delay */
} biquad_filter_t;

/* High-pass filter state (DC removal) */
typedef struct {
    float alpha;
    float prev_input;
    float prev_output;
} highpass_dc_filter_t;

/* Pan-Tompkins detector state */
typedef struct {
    /* Derivative filter */
    float deriv_buf[5];
    int deriv_idx;

    /* Squaring (implicit) */

    /* Moving average integrator */
    float integ_buf[PT_INTEGRATION_WINDOW];
    int integ_idx;
    float integ_sum;

    /* Thresholds */
    float threshold_i1;    /* Signal threshold */
    float threshold_i2;    /* Noise threshold */
    float spk_i;           /* Signal peak running estimate */
    float npk_i;           /* Noise peak running estimate */

    /* Peak detection */
    float peak_val;
    int peak_idx;
    int sample_count;
    int last_r_peak_idx;
    bool searching_back;

    /* RR interval tracking */
    int rr_intervals[HR_RR_BUFFER_SIZE];
    int rr_idx;
    int rr_count;
    float rr_average;

    /* Initialization */
    bool initialized;
    int init_samples;
} pan_tompkins_state_t;

/* Heart rate result */
typedef struct {
    float heart_rate_bpm;
    int rr_interval_ms;
    bool r_peak_detected;
    bool valid;
} hr_result_t;

/* Signal processing pipeline state */
typedef struct {
    /* DC removal high-pass (0.05 Hz) */
    highpass_dc_filter_t hp_dc;

    /* Low-pass filter (40 Hz) - 2nd order Butterworth */
    biquad_filter_t lp_filter;

    /* Notch filter (50 Hz) */
    biquad_filter_t notch_filter;

    /* Pan-Tompkins R-peak detector */
    pan_tompkins_state_t pt_state;

    /* Current heart rate */
    float current_hr_bpm;
    bool hr_valid;
} signal_pipeline_t;

/**
 * @brief Initialize the signal processing pipeline
 * @param pipeline Pointer to pipeline state
 */
void signal_pipeline_init(signal_pipeline_t *pipeline);

/**
 * @brief Process a single ECG sample through the pipeline
 * @param pipeline Pointer to pipeline state
 * @param raw_sample Raw ADC sample (24-bit signed, as float)
 * @param result Pointer to store heart rate result
 * @return Filtered ECG sample value
 */
float signal_pipeline_process(signal_pipeline_t *pipeline, float raw_sample, hr_result_t *result);

/**
 * @brief Reset the pipeline state
 * @param pipeline Pointer to pipeline state
 */
void signal_pipeline_reset(signal_pipeline_t *pipeline);

/**
 * @brief Get current heart rate
 * @param pipeline Pointer to pipeline state
 * @return Heart rate in BPM, or 0 if not valid
 */
float signal_pipeline_get_hr(signal_pipeline_t *pipeline);

#endif /* SIGNAL_PROCESSING_H */