#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    HIT_IDLE,
    HIT_SWING,
    HIT_RECOVER,
} hit_state_t;

typedef struct {
    int start_dps;
    int drop_dps;
    int brake_mg;
    int cooldown_ms;
} hit_config_t;

extern const hit_config_t HIT_DEFAULT_CONFIG;

typedef struct {
    hit_state_t state;
    float peak_dps;
    float last_stroke_dps;
    float sustained_dps;
    float brake_g;
    int64_t phase_start_ms;
    int64_t settled_since_ms;
    int64_t next_hit_ms;
    unsigned low_speed_samples;
} hit_detector_t;

// Returns 0 until a hit is detected, then returns its MIDI velocity.
uint8_t hit_detector_update(hit_detector_t *detector, const hit_config_t *config, int64_t now_ms,
                            float speed_dps, float stroke_dps, float dynamic_g, bool can_start, bool returning);
