#include <assert.h>
#include <stdio.h>

#include "hit_detector.h"

static uint8_t down(hit_detector_t *detector, const hit_config_t *config,
                    int64_t time, float speed, float brake)
{
    return hit_detector_update(detector, config, time, speed, speed, brake, true, false);
}

static uint8_t up(hit_detector_t *detector, const hit_config_t *config, int64_t time)
{
    return hit_detector_update(detector, config, time, 150, 0, 0.3f, false, true);
}

static void consecutive_downstrokes(void)
{
    hit_detector_t detector = {0};
    hit_config_t config = HIT_DEFAULT_CONFIG;
    config.cooldown_ms = 45;

    assert(down(&detector, &config, 10, 120, 0) == 0);
    assert(down(&detector, &config, 20, 200, 0.05f) == 0);
    assert(down(&detector, &config, 30, 85, 0.35f) == 80);
    // Recovery happens before the 45 ms minimum has elapsed. Each return
    // frame remains above the old low-speed requirement.
    assert(up(&detector, &config, 40) == 0);
    assert(up(&detector, &config, 50) == 0);
    assert(down(&detector, &config, 60, 120, 0) == 0);
    assert(down(&detector, &config, 70, 205, 0.05f) == 0);
    assert(down(&detector, &config, 80, 85, 0.35f) == 80);
}

static void minimum_interval_still_applies(void)
{
    hit_detector_t detector = {0};
    const hit_config_t config = HIT_DEFAULT_CONFIG;
    assert(down(&detector, &config, 10, 120, 0) == 0);
    assert(down(&detector, &config, 20, 200, 0) == 0);
    assert(down(&detector, &config, 30, 85, 0.35f) == 80);
    assert(up(&detector, &config, 40) == 0);
    assert(down(&detector, &config, 50, 120, 0) == 0);
    assert(down(&detector, &config, 60, 200, 0) == 0);
    assert(down(&detector, &config, 70, 85, 0.35f) == 0);
    assert(up(&detector, &config, 80) == 0);
    assert(down(&detector, &config, 90, 120, 0) == 0);
    assert(down(&detector, &config, 100, 200, 0) == 0);
    assert(down(&detector, &config, 110, 85, 0.35f) == 80);
}

static void reversal_can_complete_preceding_downstroke(void)
{
    hit_detector_t detector = {0};
    const hit_config_t config = HIT_DEFAULT_CONFIG;
    assert(up(&detector, &config, 10) == 0);
    assert(up(&detector, &config, 20) == 0);
    assert(down(&detector, &config, 30, 130, 0) == 0);
    assert(down(&detector, &config, 40, 215, 0) == 0);
    assert(up(&detector, &config, 50) == 80);
    assert(up(&detector, &config, 60) == 0);
}

static uint8_t stroke(float first, float second, float brake)
{
    hit_detector_t detector = {0};
    down(&detector, &HIT_DEFAULT_CONFIG, 10, first, 0);
    down(&detector, &HIT_DEFAULT_CONFIG, 20, second, 0);
    return down(&detector, &HIT_DEFAULT_CONFIG, 30, 20, brake);
}

int main(void)
{
    assert(stroke(110, 145, 1.5f) == 40);
    assert(stroke(200, 270, 1.5f) == 80);
    assert(stroke(130, 900, 1.5f) != 120);
    assert(stroke(420, 500, 0.7f) == 120);
    assert(stroke(420, 500, 0.3f) == 80);
    consecutive_downstrokes();
    minimum_interval_still_applies();
    reversal_can_complete_preceding_downstroke();
    puts("PASS: consecutive strokes at 50 ms, minimum interval, and return filtering.");
    return 0;
}
