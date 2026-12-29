#include <assert.h>
#include <math.h>
#include <stdio.h>

#include "angle_aim.h"

static void hold(angle_aim_t *aim, int64_t start, aim_vector_t up)
{
    for (int i = 0; i < 1000; i += 10) {
        angle_aim_update(aim, start + i, up, (aim_vector_t){0});
    }
}

static void check_drum_boundaries(void)
{
    assert(angle_drum_note(0, -30) == 42);
    assert(angle_drum_note(60, 0) == 38);
    assert(angle_drum_note(120, 0) == 45);
    assert(angle_drum_note(146.5f, 33.1f) == 45);
    assert(angle_drum_note(180, 59.9f) == 45);
    assert(angle_drum_note(59.9f, 60) == 42);
    assert(angle_drum_note(60, 60) == 38);
    assert(angle_drum_note(119.9f, 60.04f) == 38);
    assert(angle_drum_note(120, 60) == 45);
    assert(angle_drum_note(59.9f, 60.1f) == 49);
    assert(angle_drum_note(60, 60.1f) == 36);
    assert(angle_drum_note(119.9f, 60.1f) == 36);
    assert(angle_drum_note(120, 60.1f) == 46);
    assert(angle_drum_note(180, 90) == 46);
    assert(angle_drum_note(-.1f, 0) == 0);
    assert(angle_drum_note(181, 0) == 0);
    assert(angle_drum_note(90, -30.1f) == 0);
}

static void check_calibrated_motion(void)
{
    const aim_vector_t level = {0, 0, 1};
    angle_aim_t aim = {0};
    assert(!angle_aim_command(&aim, 2, 0));
    assert(angle_aim_command(&aim, 1, 0));
    hold(&aim, 0, level);
    assert(aim.phase == AIM_WAIT_RAISED);

    assert(angle_aim_command(&aim, 2, 1000));
    hold(&aim, 1000, level);
    assert(aim.phase == AIM_WAIT_RAISED && aim.error == AIM_BAD_TILT);
    assert(angle_aim_command(&aim, 2, 2000));
    hold(&aim, 2000, (aim_vector_t){.8660254f, 0, .5f});
    assert(aim.phase == AIM_ACTIVE && aim.note == 38 && fabsf(aim.azimuth - 90) < .1f);
    assert(fabsf(aim.pitch - 60) < .1f);

    // Tip lowers 60 degrees in 300 ms, with matching body-frame gravity.
    for (int i = 1; i <= 30; ++i) {
        const float pitch = (60.0f - i * 2.0f) * .01745329252f;
        angle_aim_update(&aim, 2990 + i * 10,
                         (aim_vector_t){sinf(pitch), 0, cosf(pitch)}, (aim_vector_t){0, 200, 0});
        assert(aim.pitch_rate < -199.0f);
    }
    assert(fabsf(aim.pitch) < .2f && aim.note == 38);
    // Turn left by 50 degrees while level, then re-center.
    for (int i = 1; i <= 50; ++i) {
        angle_aim_update(&aim, 3290 + i * 10, level, (aim_vector_t){0, 0, 100});
    }
    assert(fabsf(aim.azimuth - 40) < .2f && aim.note == 42);
    assert(angle_aim_command(&aim, 3, 3800));
    hold(&aim, 3800, level);
    assert(aim.phase == AIM_ACTIVE && aim.note == 38 && fabsf(aim.azimuth - 90) < .1f);
    for (int i = 1; i <= 50; ++i) {
        angle_aim_update(&aim, 4790 + i * 10, level, (aim_vector_t){0, 0, -100});
    }
    assert(fabsf(aim.azimuth - 140) < .2f && aim.note == 45);
    assert(angle_aim_command(&aim, 0, 5300) && aim.phase == AIM_OFF && !aim.note);
}

static void check_column_stability(void)
{
    const aim_vector_t level = {0, 0, 1};
    angle_aim_t aim = {.phase = AIM_ACTIVE, .up = level, .forward = {1, 0, 0},
                       .shaft = {1, 0, 0}, .azimuth = 90};
    for (int i = 1; i <= 35; ++i) {
        angle_aim_update(&aim, i * 10, level, (aim_vector_t){0, 0, 100});
        assert(aim.note == 38);
    }
    angle_aim_update(&aim, 360, level, (aim_vector_t){0, 0, 400});
    assert(aim.note == 38);
    angle_aim_update(&aim, 370, level, (aim_vector_t){0, 0, -400});
    assert(aim.note == 38);
    for (int i = 38; i <= 42; ++i) {
        angle_aim_update(&aim, i * 10, level, (aim_vector_t){0, 0, 100});
    }
    assert(aim.note == 42);
    for (int i = 43; i <= 54; ++i) {
        angle_aim_update(&aim, i * 10, level, (aim_vector_t){0, 0, -100});
    }
    assert(aim.note == 38);
    for (int i = 55; i <= 1054; ++i) {
        angle_aim_update(&aim, i * 10, level, (aim_vector_t){0, 0, 1});
    }
    assert(aim.gyro_bias.z > .95f);
}

int main(void)
{
    check_drum_boundaries();
    check_calibrated_motion();
    check_column_stability();
    puts("PASS: six studio drum zones, calibration and rejection, signed downswing, left/right and re-centering");
    return 0;
}
