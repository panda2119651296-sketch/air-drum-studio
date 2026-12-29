#include "studio_usb.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_check.h"
#include "esp_mac.h"
#include "esp_timer.h"
#include "tinyusb.h"
#include "tinyusb_cdc_acm.h"
#include "tinyusb_default_config.h"

enum {
    PROTOCOL_VERSION = 1,
    CONFIGURATION_LENGTH = TUD_CONFIG_DESC_LEN + TUD_CDC_DESC_LEN + TUD_MIDI_DESC_LEN,
};

static const uint8_t configuration[] = {
    TUD_CONFIG_DESCRIPTOR(1, 4, 0, CONFIGURATION_LENGTH, 0, 100),
    TUD_CDC_DESCRIPTOR(0, 5, 0x81, 8, 0x02, 0x82, 64),
    TUD_MIDI_DESCRIPTOR(2, 4, 0x03, 0x83, 64),
};

static char usb_serial[sizeof("AIRDRUM-000000000000")];
static char midi_name[sizeof("Air Drum MIDI 0000")];
static const char *strings[] = {
    (const char[]){0x09, 0x04},
    "ESP32-S3",
    midi_name,
    usb_serial,
    midi_name,
    "Air Drum Studio",
};

static bool settings_pending;
static bool aim_pending;

esp_err_t studio_usb_init(void)
{
    uint8_t mac[6];
    ESP_RETURN_ON_ERROR(esp_efuse_mac_get_default(mac), "studio_usb", "Read hardware MAC");
    snprintf(usb_serial, sizeof(usb_serial), "AIRDRUM-%02X%02X%02X%02X%02X%02X",
             (unsigned)mac[0], (unsigned)mac[1], (unsigned)mac[2],
             (unsigned)mac[3], (unsigned)mac[4], (unsigned)mac[5]);
    snprintf(midi_name, sizeof(midi_name), "Air Drum MIDI %02X%02X", (unsigned)mac[4], (unsigned)mac[5]);

    tinyusb_config_t usb = TINYUSB_DEFAULT_CONFIG();
    usb.descriptor.string = strings;
    usb.descriptor.string_count = sizeof(strings) / sizeof(strings[0]);
    usb.descriptor.full_speed_config = configuration;
    ESP_RETURN_ON_ERROR(tinyusb_driver_install(&usb), "studio_usb", "Install TinyUSB");
    const tinyusb_config_cdcacm_t cdc = {.cdc_port = TINYUSB_CDC_ACM_0};
    return tinyusb_cdcacm_init(&cdc);
}

static bool write_line(const char *format, ...)
{
    if (!tud_cdc_connected()) {
        return false;
    }
    char line[144];
    va_list args;
    va_start(args, format);
    int length = vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    if (length <= 0 || length >= sizeof(line) ||
        (uint32_t)length > tud_cdc_write_available()) {
        return false;
    }
    tud_cdc_write(line, (uint32_t)length);
    tud_cdc_write_flush();
    return true;
}

void studio_report_settings(const studio_settings_t *s)
{
    const hit_config_t *c = &s->config;
    settings_pending = !write_line("A,%u,%u,%d,%d,%d,%d,%u\n", PROTOCOL_VERSION,
                                   (unsigned)s->note, c->start_dps, c->drop_dps, c->brake_mg,
                                   c->cooldown_ms, (unsigned)s->chip_id);
}

void studio_report_hit(int64_t now_ms, uint8_t note, uint8_t velocity, char source)
{
    write_line("H,%lld,%u,%u,%c\n", (long long)now_ms, (unsigned)note, (unsigned)velocity, source);
}

void studio_report_direction(const studio_settings_t *s)
{
    write_line("D,%d,%d,%d,%d\n", (int)s->direction, (int)lroundf(s->down_axis.x * 1000),
               (int)lroundf(s->down_axis.y * 1000), (int)lroundf(s->down_axis.z * 1000));
}

void studio_report_aim(const angle_aim_t *aim)
{
    aim_pending = !write_line("Z,%d,%d,%d,%u,%d\n", (int)aim->phase, (int)lroundf(aim->azimuth * 10),
                             (int)lroundf(aim->pitch * 10), (unsigned)aim->note, (int)aim->error);
}

void studio_report_filtered(int64_t now_ms)
{
    write_line("F,%lld\n", (long long)now_ms);
}

void studio_report_sample(int64_t now_ms, const imu_sample_t *s, float speed,
                          float dynamic_g, const hit_detector_t *d)
{
    write_line("S,%lld,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n", (long long)now_ms,
               (int)lroundf(s->ax * 1000), (int)lroundf(s->ay * 1000), (int)lroundf(s->az * 1000),
               (int)lroundf(s->gx), (int)lroundf(s->gy), (int)lroundf(s->gz), (int)lroundf(speed),
               (int)lroundf(dynamic_g * 1000), (int)lroundf(d->peak_dps),
               (int)lroundf(d->brake_g * 1000), (int)d->state);
}

static bool parse_list(const char *text, long *values, size_t count)
{
    for (size_t i = 0; i < count; ++i) {
        if (*text < '0' || *text > '9') {
            return false;
        }
        char *end;
        values[i] = strtol(text, &end, 10);
        if (i + 1 == count) {
            return *end == '\0';
        }
        if (*end != ',') {
            return false;
        }
        text = end + 1;
    }
    return false;
}

static bool handle_command(const char *line, studio_settings_t *s, int64_t now_ms)
{
    long values[4];
    if (!strcmp(line, "P")) {
        studio_report_settings(s);
        studio_report_direction(s);
        studio_report_aim(&s->aim);
        // Sequence zero advertises optional clock synchronization support.
        write_line("T,0,%lld\n", (long long)esp_timer_get_time());
    } else if (!strncmp(line, "T,", 2) && parse_list(line + 2, values, 1) && values[0] > 0) {
        write_line("T,%ld,%lld\n", values[0], (long long)esp_timer_get_time());
    } else if (!strncmp(line, "Q,", 2) && parse_list(line + 2, values, 1) &&
               values[0] <= 3 && (values[0] == 0 || s->chip_id) &&
               angle_aim_command(&s->aim, (unsigned)values[0], now_ms)) {
        if (s->direction == DIRECTION_LEARNING) {
            s->direction = DIRECTION_BOTH;
        }
        if (!values[0]) {
            studio_report_direction(s);
        }
        studio_report_aim(&s->aim);
        return true;
    } else if (!strcmp(line, "L") && s->aim.phase == AIM_OFF) {
        s->direction = DIRECTION_LEARNING;
        s->learn_until_ms = now_ms + 6000;
        s->down_axis = (swing_axis_t){0};
        studio_report_direction(s);
        return true;
    } else if (!strcmp(line, "D") && s->aim.phase == AIM_OFF) {
        s->direction = DIRECTION_BOTH;
        s->down_axis = (swing_axis_t){0};
        studio_report_direction(s);
        return true;
    } else if (!strncmp(line, "N,", 2) && parse_list(line + 2, values, 1) &&
               values[0] >= 35 && values[0] <= 81) {
        s->note = (uint8_t)values[0];
        studio_report_settings(s);
    } else if (!strncmp(line, "C,", 2) && parse_list(line + 2, values, 4) &&
               values[0] >= 45 && values[0] <= 260 && values[1] >= 20 && values[1] <= values[0] &&
               values[2] >= 30 && values[2] <= 500 && values[3] >= 40 && values[3] <= 240) {
        s->config = (hit_config_t){(int)values[0], (int)values[1], (int)values[2], (int)values[3]};
        studio_report_settings(s);
        return true;
    } else {
        write_line("E,invalid_command\n");
    }
    return false;
}

bool studio_poll(studio_settings_t *s, int64_t now_ms)
{
    static char line[64];
    static size_t used;
    static bool discard;
    static bool was_connected;
    if (!tud_cdc_connected()) {
        was_connected = false;
        used = 0;
        discard = false;
        return false;
    }
    if (!was_connected || settings_pending) {
        studio_report_settings(s);
        studio_report_direction(s);
    }
    if (!was_connected || aim_pending) {
        studio_report_aim(&s->aim);
    }
    was_connected = true;

    char input[64];
    const uint32_t length = tud_cdc_read(input, sizeof(input));
    bool changed = false;
    for (uint32_t i = 0; i < length; ++i) {
        const char ch = input[i];
        if (ch == '\n') {
            if (used && !discard) {
                line[used] = '\0';
                changed |= handle_command(line, s, now_ms);
            }
            used = 0;
            discard = false;
        } else if (ch != '\r' && !discard) {
            if (used < sizeof(line) - 1) {
                line[used++] = ch;
            } else {
                discard = true;
            }
        }
    }
    return changed;
}
