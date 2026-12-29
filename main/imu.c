#include "imu.h"

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

enum {
    SDA_GPIO = 8,
    SCL_GPIO = 9,
    I2C_SPEED_HZ = 100000,
    I2C_TIMEOUT_MS = 20,
    MPU6050_ID = 0x68,
    MPU6500_ID = 0x70,
    REG_SMPLRT_DIV = 0x19,
    REG_ACCEL_CONFIG2 = 0x1d,
    REG_ACCEL_XOUT_H = 0x3b,
    REG_PWR_MGMT_1 = 0x6b,
    REG_WHO_AM_I = 0x75,
};

static const char *TAG = "imu";

static esp_err_t read_registers(const imu_t *imu, uint8_t first, uint8_t *data, size_t size)
{
    return i2c_master_transmit_receive(imu->device, &first, 1, data, size, I2C_TIMEOUT_MS);
}

static esp_err_t configure_sensor(imu_t *imu, uint8_t address)
{
    uint8_t id = 0;
    esp_err_t err = read_registers(imu, REG_WHO_AM_I, &id, 1);
    if (err != ESP_OK) {
        return err;
    }
    if (id != MPU6050_ID && id != MPU6500_ID) {
        ESP_LOGW(TAG, "Unsupported WHO_AM_I=0x%02x at 0x%02x", (unsigned)id, (unsigned)address);
        return ESP_ERR_INVALID_RESPONSE;
    }

    // Select CLKSEL=1 and clear SLEEP.
    const uint8_t wake[] = {REG_PWR_MGMT_1, 0x01};
    err = i2c_master_transmit(imu->device, wake, sizeof(wake), I2C_TIMEOUT_MS);
    if (err != ESP_OK) {
        return err;
    }
    vTaskDelay(pdMS_TO_TICKS(100));

    const uint8_t setup[] = {
        REG_SMPLRT_DIV,
        9,      // 1 kHz / (9 + 1) = 100 Hz.
        0x03,   // DLPF enabled, gyro bandwidth about 42 Hz.
        0x10,   // GYRO_CONFIG FS_SEL=2, +/-1000 degrees/s.
        0x08,   // ACCEL_CONFIG AFS_SEL=1, +/-4 g.
    };
    err = i2c_master_transmit(imu->device, setup, sizeof(setup), I2C_TIMEOUT_MS);
    if (err == ESP_OK && id == MPU6500_ID) {
        const uint8_t filter[] = {REG_ACCEL_CONFIG2, 0x03}; // 41 Hz accel DLPF.
        err = i2c_master_transmit(imu->device, filter, sizeof(filter), I2C_TIMEOUT_MS);
    }
    if (err == ESP_OK) {
        imu->chip_id = id;
        ESP_LOGI(TAG, "Address=0x%02x WHO_AM_I=0x%02x", (unsigned)address, (unsigned)id);
    }
    return err;
}

esp_err_t imu_init(imu_t *imu)
{
    const i2c_master_bus_config_t config = {
        .i2c_port = I2C_NUM_0,
        .sda_io_num = SDA_GPIO,
        .scl_io_num = SCL_GPIO,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    return i2c_new_master_bus(&config, &imu->bus);
}

esp_err_t imu_attach(imu_t *imu)
{
    const uint8_t addresses[] = {0x68, 0x69};
    esp_err_t result = ESP_ERR_NOT_FOUND;
    for (size_t i = 0; i < sizeof(addresses); ++i) {
        esp_err_t err = i2c_master_probe(imu->bus, addresses[i], I2C_TIMEOUT_MS);
        if (err != ESP_OK) {
            if (err != ESP_ERR_NOT_FOUND) {
                result = err;
            }
            continue;
        }
        const i2c_device_config_t config = {
            .dev_addr_length = I2C_ADDR_BIT_LEN_7,
            .device_address = addresses[i],
            .scl_speed_hz = I2C_SPEED_HZ,
        };
        err = i2c_master_bus_add_device(imu->bus, &config, &imu->device);
        if (err != ESP_OK) {
            return err;
        }
        err = configure_sensor(imu, addresses[i]);
        if (err == ESP_OK) {
            return ESP_OK;
        }
        imu_detach(imu);
        result = err;
    }
    return result;
}

static int16_t signed_be16(const uint8_t *bytes)
{
    const int32_t word = ((int32_t)bytes[0] << 8) | bytes[1];
    return (int16_t)(word >= 0x8000 ? word - 0x10000 : word);
}

esp_err_t imu_read(const imu_t *imu, imu_sample_t *sample)
{
    uint8_t data[14];
    const esp_err_t err = read_registers(imu, REG_ACCEL_XOUT_H, data, sizeof(data));
    if (err != ESP_OK) {
        return err;
    }
    const float accel_lsb_per_g = 8192.0f;
    const float gyro_lsb_per_dps = 32.8f;
    *sample = (imu_sample_t){
        .ax = signed_be16(data) / accel_lsb_per_g,
        .ay = signed_be16(data + 2) / accel_lsb_per_g,
        .az = signed_be16(data + 4) / accel_lsb_per_g,
        .gx = signed_be16(data + 8) / gyro_lsb_per_dps,
        .gy = signed_be16(data + 10) / gyro_lsb_per_dps,
        .gz = signed_be16(data + 12) / gyro_lsb_per_dps,
    };
    return ESP_OK;
}

void imu_detach(imu_t *imu)
{
    ESP_ERROR_CHECK(i2c_master_bus_rm_device(imu->device));
    imu->device = NULL;
    imu->chip_id = 0;
}
