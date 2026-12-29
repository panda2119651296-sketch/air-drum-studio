#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    float x, y, z;
} aim_vector_t;

typedef enum {
    AIM_OFF = 0,
    AIM_CAPTURE_LEVEL,
    AIM_WAIT_RAISED,
    AIM_CAPTURE_RAISED,
    AIM_ACTIVE,
    AIM_RECENTER,
} aim_phase_t;

typedef enum {
    AIM_OK = 0,
    AIM_TIMEOUT,
    AIM_BAD_TILT,
    AIM_NOT_LEVEL,
} aim_error_t;

typedef struct {
    aim_phase_t phase;
    aim_error_t error;
    uint8_t note;
    int side;
    int pending_side;
    unsigned side_samples;
    float still_seconds;
    float azimuth;
    float pitch;
    float pitch_rate;
    aim_vector_t shaft;
    aim_vector_t up;
    aim_vector_t forward;
    aim_vector_t gyro_bias;
    aim_vector_t level_up;
    aim_vector_t capture_anchor;
    aim_vector_t sum_up;
    aim_vector_t sum_gyro;
    unsigned samples;
    int64_t capture_after_ms;
    int64_t captured_since_ms;
    int64_t capture_deadline_ms;
    int64_t last_sample_ms;
} angle_aim_t;

uint8_t angle_drum_note(float azimuth, float pitch);
bool angle_aim_command(angle_aim_t *aim, unsigned command, int64_t now_ms);
bool angle_aim_update(angle_aim_t *aim, int64_t now_ms, aim_vector_t accel, aim_vector_t gyro);
