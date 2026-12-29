#include <math.h>
#include <stdbool.h>

#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "tinyusb.h"

#include "studio_usb.h"

static const char *TAG = "air_drum";
static const float min_direction_overlap = 0.50f;
static const uint8_t drum_notes[] = {36, SNARE, CLOSED_HAT, 46, 45, 49};

enum {
    BOOT_BUTTON = GPIO_NUM_0,
    SAMPLE_INTERVAL_MS = 10,
    STUDIO_INTERVAL_MS = 20,
    DEBOUNCE_MS = 30,
    IMU_RETRY_MS = 1000,
    MIDI_CHANNEL = 9, // Zero-indexed MIDI channel 10.
    PREVIEW_VELOCITY = 80,
    NOTE_LENGTH_MS = 25,
    NOTE_ON = 0x90,
    NOTE_OFF = 0x80,
};

typedef struct {
    uint8_t active_note;
    int64_t note_end_ms;
} midi_output_t;

typedef struct {
    bool raw_pressed;
    bool stable_pressed;
    int64_t last_change_ms;
} button_t;

static bool button_pressed(button_t *button, int64_t now_ms)
{
    const bool pressed = gpio_get_level(BOOT_BUTTON) == 0;
    if (pressed != button->raw_pressed) {
        button->raw_pressed = pressed;
        button->last_change_ms = now_ms;
    }
    if (pressed != button->stable_pressed && now_ms - button->last_change_ms >= DEBOUNCE_MS) {
        button->stable_pressed = pressed;
        return pressed;
    }
    return false;
}

static uint8_t next_drum(uint8_t current)
{
    const size_t count = sizeof(drum_notes) / sizeof(drum_notes[0]);
    for (size_t i = 0; i < count; ++i) {
        if (drum_notes[i] == current) {
            return drum_notes[(i + 1) % count];
        }
    }
    return drum_notes[0];
}

static bool finish_note(midi_output_t *output)
{
    if (!output->active_note) {
        return true;
    }
    const uint8_t packet[] = {
        MIDI_CIN_NOTE_OFF, NOTE_OFF | MIDI_CHANNEL, output->active_note, 0,
    };
    if (!tud_midi_packet_write(packet)) {
        return false;
    }
    output->active_note = 0;
    return true;
}

static void send_drum(midi_output_t *output, int64_t now_ms, uint8_t note, uint8_t velocity)
{
    if (!tud_midi_mounted() || !finish_note(output)) {
        return;
    }
    const uint8_t packet[] = {MIDI_CIN_NOTE_ON, NOTE_ON | MIDI_CHANNEL, note, velocity};
    if (tud_midi_packet_write(packet)) {
        output->active_note = note;
        output->note_end_ms = now_ms + NOTE_LENGTH_MS;
        ESP_LOGI(TAG, "note=%u velocity=%u", (unsigned)note, (unsigned)velocity);
    }
}

static void service_midi(midi_output_t *output, int64_t now_ms)
{
    if (!tud_midi_mounted()) {
        output->active_note = 0;
        return;
    }

    // The class presents two USB endpoints. Drain host packets even though
    // this prototype only uses the outgoing note stream.
    uint8_t input_packet[4];
    for (int i = 0; i < 16 && tud_midi_packet_read(input_packet); ++i) {
    }

    if (output->active_note && now_ms >= output->note_end_ms) {
        finish_note(output);
    }
}

static float axis_overlap(swing_axis_t a, swing_axis_t b)
{
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

void app_main(void)
{
    const gpio_config_t button_config = {
        .pin_bit_mask = 1ULL << BOOT_BUTTON,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&button_config));

    ESP_ERROR_CHECK(studio_usb_init());

    imu_t imu = {0};
    ESP_ERROR_CHECK(imu_init(&imu));
    hit_detector_t detector = {0};
    swing_axis_t peak_axis = {0};
    midi_output_t output = {0};
    button_t button = {0};
    studio_settings_t studio = {.config = HIT_DEFAULT_CONFIG, .note = SNARE};
    int64_t next_attach_ms = 0;
    int64_t next_studio_ms = 0;
    int64_t next_aim_ms = 0;
    int64_t next_filter_report_ms = 0;
    uint8_t swing_note = 0;
    TickType_t next_tick = xTaskGetTickCount();

    while (true) {
        const int64_t now_ms = esp_timer_get_time() / 1000;
        if (studio_poll(&studio, now_ms)) {
            detector = (hit_detector_t){0};
            swing_note = 0;
        }
        if (studio.direction == DIRECTION_LEARNING && now_ms >= studio.learn_until_ms) {
            studio.direction = DIRECTION_TIMEOUT;
            studio_report_direction(&studio);
            detector = (hit_detector_t){0};
        }
        service_midi(&output, now_ms);
        if (button_pressed(&button, now_ms)) {
            studio.note = next_drum(studio.note);
            studio_report_settings(&studio);
            studio_report_hit(now_ms, studio.note, PREVIEW_VELOCITY, 'B');
            send_drum(&output, now_ms, studio.note, PREVIEW_VELOCITY);
        }

        if (imu.device) {
            imu_sample_t sample;
            const esp_err_t err = imu_read(&imu, &sample);
            if (err != ESP_OK) {
                ESP_LOGW(TAG, "I2C read failed: %s", esp_err_to_name(err));
                imu_detach(&imu);
                studio.chip_id = 0;
                studio_report_settings(&studio);
                if (studio.aim.phase != AIM_OFF) {
                    angle_aim_command(&studio.aim, 0, now_ms);
                    studio_report_aim(&studio.aim);
                }
                detector = (hit_detector_t){0};
                next_attach_ms = now_ms + IMU_RETRY_MS;
            } else {
                const float speed_dps = sqrtf(sample.gx * sample.gx + sample.gy * sample.gy +
                                              sample.gz * sample.gz);
                const float accel_g = sqrtf(sample.ax * sample.ax + sample.ay * sample.ay +
                                            sample.az * sample.az);
                const float dynamic_g = fabsf(accel_g - 1.0f);
                const uint8_t previous_zone = studio.aim.note;
                const bool aim_changed = angle_aim_update(
                    &studio.aim, now_ms, (aim_vector_t){sample.ax, sample.ay, sample.az},
                    (aim_vector_t){sample.gx, sample.gy, sample.gz});
                if (aim_changed) {
                    detector = (hit_detector_t){0};
                    swing_note = 0;
                }
                if (aim_changed || (studio.aim.phase == AIM_ACTIVE && now_ms >= next_aim_ms)) {
                    studio_report_aim(&studio.aim);
                    next_aim_ms = now_ms + 100;
                }

                swing_axis_t axis = {0};
                if (speed_dps >= 1.0f) {
                    axis = (swing_axis_t){sample.gx / speed_dps, sample.gy / speed_dps,
                                          sample.gz / speed_dps};
                }
                const bool aimed = studio.aim.phase == AIM_ACTIVE;
                const bool fixed = studio.aim.phase == AIM_OFF;
                const bool directional = fixed && studio.direction == DIRECTION_DOWN_ONLY;
                float overlap = directional ? axis_overlap(axis, studio.down_axis) : 1.0f;
                if (aimed && speed_dps >= 1.0f) {
                    overlap = -studio.aim.pitch_rate / speed_dps;
                }
                const bool can_start = (fixed || aimed) && overlap >= min_direction_overlap && !aim_changed;
                const bool returning = (directional || aimed) && overlap <= -min_direction_overlap &&
                                       speed_dps >= studio.config.start_dps * 0.45f;
                const hit_state_t prior_state = detector.state;
                if ((directional || aimed) && returning && prior_state != HIT_SWING &&
                    speed_dps >= studio.config.start_dps &&
                    now_ms >= next_filter_report_ms) {
                    studio_report_filtered(now_ms);
                    next_filter_report_ms = now_ms + 350;
                }
                if (prior_state == HIT_SWING && !returning && speed_dps >= detector.peak_dps) {
                    peak_axis = axis;
                }
                // Exclude sideways turns and twisting from the strength of a downstroke.
                const float stroke_dps = aimed ? fmaxf(0.0f, -studio.aim.pitch_rate) :
                                         directional ? fmaxf(0.0f, overlap * speed_dps) : speed_dps;
                const uint8_t velocity = hit_detector_update(&detector, &studio.config, now_ms,
                                                             speed_dps, stroke_dps, dynamic_g, can_start, returning);
                if (prior_state != HIT_SWING && detector.state == HIT_SWING) {
                    peak_axis = axis;
                    // Latch the aim immediately before the downswing. Crossing
                    // another boundary during the stroke must not change it.
                    swing_note = aimed ? previous_zone : 0;
                }
                if (velocity) {
                    if (fixed && studio.direction == DIRECTION_LEARNING) {
                        studio.down_axis = peak_axis;
                        studio.direction = DIRECTION_DOWN_ONLY;
                        studio_report_direction(&studio);
                    } else if (directional &&
                               axis_overlap(peak_axis, studio.down_axis) < min_direction_overlap) {
                        studio_report_filtered(now_ms);
                        detector.next_hit_ms = now_ms;
                    } else {
                        const uint8_t note = aimed ? swing_note : studio.note;
                        if (note) {
                            studio_report_hit(now_ms, note, velocity, 'G');
                            send_drum(&output, now_ms, note, velocity);
                        }
                    }
                }
                if (now_ms >= next_studio_ms) {
                    studio_report_sample(now_ms, &sample, speed_dps, dynamic_g, &detector);
                    next_studio_ms = now_ms + STUDIO_INTERVAL_MS;
                }
            }
        } else if (now_ms >= next_attach_ms) {
            const esp_err_t err = imu_attach(&imu);
            if (err != ESP_OK) {
                ESP_LOGW(TAG, "IMU unavailable: %s", esp_err_to_name(err));
                next_attach_ms = now_ms + IMU_RETRY_MS;
            } else {
                studio.chip_id = imu.chip_id;
                studio_report_settings(&studio);
            }
            next_tick = xTaskGetTickCount();
        }
        vTaskDelayUntil(&next_tick, pdMS_TO_TICKS(SAMPLE_INTERVAL_MS));
    }
}
