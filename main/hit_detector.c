#include "hit_detector.h"

const hit_config_t HIT_DEFAULT_CONFIG = {
    .start_dps = 95,
    .drop_dps = 45,
    .brake_mg = 90,
    .cooldown_ms = 75,
};

enum {
    MIN_SWING_MS = 20,
    MAX_SWING_MS = 280,
    BRAKE_GRACE_MS = 40,
    SETTLE_SAMPLES = 2,
};

static void rearm(hit_detector_t *d)
{
    // Rearming starts the next measurement. It doesn't remove the minimum
    // time between accepted hits.
    const int64_t next_hit_ms = d->next_hit_ms;
    *d = (hit_detector_t){.next_hit_ms = next_hit_ms};
}

static uint8_t stroke_velocity(const hit_detector_t *d)
{
    // A sharp stop alone must not turn a slow stroke into an accent.
    if (d->sustained_dps >= 380.0f && d->brake_g >= 0.55f) {
        return 120;
    }
    if (d->sustained_dps >= 160.0f && d->brake_g >= 0.20f) {
        return 80;
    }
    return 40;
}

uint8_t hit_detector_update(hit_detector_t *d, const hit_config_t *config, int64_t now_ms,
                            float speed_dps, float stroke_dps, float dynamic_g, bool can_start, bool returning)
{
    const float settle_dps = config->start_dps * 0.45f;
    if (d->state == HIT_RECOVER) {
        d->low_speed_samples = speed_dps < settle_dps ? d->low_speed_samples + 1 : 0;
        if (returning || d->low_speed_samples >= SETTLE_SAMPLES) {
            rearm(d);
        }
        return 0;
    }

    if (d->state == HIT_IDLE) {
        if (can_start && speed_dps >= config->start_dps) {
            d->state = HIT_SWING;
            d->phase_start_ms = now_ms;
            d->peak_dps = speed_dps;
            d->last_stroke_dps = stroke_dps;
            d->sustained_dps = 0.0f;
            d->brake_g = 0.0f;
            d->settled_since_ms = 0;
        }
        return 0;
    }

    const int64_t elapsed_ms = now_ms - d->phase_start_ms;
    if (elapsed_ms > MAX_SWING_MS) {
        d->state = HIT_RECOVER;
        return 0;
    }

    // A verified reversal ends the forward stroke even if the gyro has
    // already accelerated in the other direction between samples.
    const float forward_speed = returning ? 0.0f : speed_dps;
    if (!returning) {
        // Use the fastest adjacent pair. Limit the effect of a single gyro spike.
        const float lower = stroke_dps < d->last_stroke_dps ? stroke_dps : d->last_stroke_dps;
        const float average = 0.5f * (stroke_dps + d->last_stroke_dps);
        const float sustained = average < lower * 1.4f ? average : lower * 1.4f;
        if (sustained > d->sustained_dps) {
            d->sustained_dps = sustained;
        }
        d->last_stroke_dps = stroke_dps;
    }
    if (forward_speed >= d->peak_dps) {
        d->peak_dps = forward_speed;
        d->brake_g = 0.0f;
    } else if (forward_speed <= d->peak_dps * 0.85f && dynamic_g > d->brake_g) {
        d->brake_g = dynamic_g;
    }

    if (elapsed_ms >= MIN_SWING_MS && forward_speed <= d->peak_dps * 0.72f &&
        d->peak_dps - forward_speed >= config->drop_dps && d->brake_g * 1000.0f >= config->brake_mg) {
        if (now_ms < d->next_hit_ms) {
            d->state = HIT_RECOVER;
            return 0;
        }
        d->next_hit_ms = now_ms + config->cooldown_ms;
        const uint8_t velocity = stroke_velocity(d);
        if (returning) {
            rearm(d);
            return velocity;
        }
        d->state = HIT_RECOVER;
        d->low_speed_samples = speed_dps < settle_dps ? 1 : 0;
        return velocity;
    }
    if (returning) {
        rearm(d);
        return 0;
    }
    // The filtered accel peak can arrive after the gyro crosses the settle threshold.
    if (speed_dps < settle_dps) {
        if (d->settled_since_ms == 0) {
            d->settled_since_ms = now_ms;
        } else if (now_ms - d->settled_since_ms >= BRAKE_GRACE_MS) {
            rearm(d);
        }
    } else {
        d->settled_since_ms = 0;
    }
    return 0;
}
