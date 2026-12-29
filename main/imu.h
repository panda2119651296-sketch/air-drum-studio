#pragma once

#include "driver/i2c_master.h"

typedef struct {
    i2c_master_bus_handle_t bus;
    i2c_master_dev_handle_t device;
    uint8_t chip_id;
} imu_t;

typedef struct {
    float ax, ay, az;
    float gx, gy, gz;
} imu_sample_t;

esp_err_t imu_init(imu_t *imu);
esp_err_t imu_attach(imu_t *imu);
esp_err_t imu_read(const imu_t *imu, imu_sample_t *sample);
void imu_detach(imu_t *imu);
