#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "angle_aim.h"
#include "hit_detector.h"
#include "imu.h"

enum { SNARE = 38, CLOSED_HAT = 42 };

typedef enum {
    DIRECTION_BOTH,
    DIRECTION_LEARNING,
    DIRECTION_DOWN_ONLY,
    DIRECTION_TIMEOUT,
} direction_mode_t;

typedef struct {
    float x, y, z;
} swing_axis_t;

typedef struct {
    hit_config_t config;
    uint8_t note;
    uint8_t chip_id;
    direction_mode_t direction;
    swing_axis_t down_axis;
    int64_t learn_until_ms;
    angle_aim_t aim;
} studio_settings_t;

esp_err_t studio_usb_init(void);
bool studio_poll(studio_settings_t *settings, int64_t now_ms);
void studio_report_settings(const studio_settings_t *settings);
void studio_report_hit(int64_t now_ms, uint8_t note, uint8_t velocity, char source);
void studio_report_direction(const studio_settings_t *settings);
void studio_report_aim(const angle_aim_t *aim);
void studio_report_filtered(int64_t now_ms);
void studio_report_sample(int64_t now_ms, const imu_sample_t *sample, float speed,
                          float dynamic_g, const hit_detector_t *detector);
