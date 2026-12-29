#include "angle_aim.h"

#include <math.h>

static const float radians_per_degree = 0.01745329252f;
static const float degrees_per_radian = 57.29577951f;

uint8_t angle_drum_note(float azimuth, float pitch)
{
    if (!(azimuth >= 0.0f && azimuth <= 180.0f && pitch >= -30.0f && pitch <= 90.0f)) {
        return 0;
    }
    static const uint8_t notes[2][3] = {
        {42, 38, 45}, // Studio pads 3, 2, 5: closed hi-hat, snare, low tom.
        {49, 36, 46}, // Studio pads 6, 1, 4: crash, kick, open hi-hat.
    };
    const unsigned column = azimuth < 60.0f ? 0 : azimuth < 120.0f ? 1 : 2;
    // Match the pitch reported to Studio in tenths of a degree.
    const long pitch_tenths = lroundf(pitch * 10.0f);
    return notes[pitch_tenths > 600][column];
}

static float dot(aim_vector_t a, aim_vector_t b)
{
    return a.x * b.x + a.y * b.y + a.z * b.z;
}

static aim_vector_t scale(aim_vector_t a, float k)
{
    return (aim_vector_t){a.x * k, a.y * k, a.z * k};
}

static aim_vector_t add(aim_vector_t a, aim_vector_t b)
{
    return (aim_vector_t){a.x + b.x, a.y + b.y, a.z + b.z};
}

static aim_vector_t cross(aim_vector_t a, aim_vector_t b)
{
    return (aim_vector_t){a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}

static aim_vector_t unit(aim_vector_t a)
{
    const float norm = sqrtf(dot(a, a));
    return norm > 0.0001f ? scale(a, 1.0f / norm) : (aim_vector_t){0};
}

static aim_vector_t horizontal(aim_vector_t a, aim_vector_t up)
{
    return add(a, scale(up, -dot(a, up)));
}

static void reset_capture(angle_aim_t *aim)
{
    aim->samples = 0;
    aim->sum_up = (aim_vector_t){0};
    aim->sum_gyro = (aim_vector_t){0};
}

bool angle_aim_command(angle_aim_t *aim, unsigned command, int64_t now_ms)
{
    switch (command) {
    case 0:
        *aim = (angle_aim_t){0};
        return true;
    case 1:
        *aim = (angle_aim_t){.phase = AIM_CAPTURE_LEVEL};
        break;
    case 2:
        if (aim->phase != AIM_WAIT_RAISED) {
            return false;
        }
        aim->phase = AIM_CAPTURE_RAISED;
        break;
    case 3:
        if (aim->phase != AIM_ACTIVE) {
            return false;
        }
        aim->phase = AIM_RECENTER;
        break;
    default:
        return false;
    }
    aim->error = AIM_OK;
    aim->note = 0;
    aim->capture_after_ms = now_ms + 350;
    aim->capture_deadline_ms = now_ms + 8000;
    reset_capture(aim);
    return true;
}

static void update_column(angle_aim_t *aim)
{
    // The centre keeps a six-degree margin. Confirm sideways movement over
    // three IMU samples, but allow an immediate return to the middle.
    const float az = aim->azimuth;
    int side = az < 60.0f ? -1 : az >= 120.0f ? 1 : 0;
    if (side != aim->side && az >= 54.0f && az < 126.0f) {
        side = 0;
    }
    if (side == 0 || side == aim->side) {
        aim->side = side;
        aim->side_samples = 0;
        return;
    }
    if (aim->pending_side != side) {
        aim->pending_side = side;
        aim->side_samples = 0;
    }
    if (++aim->side_samples >= 3) {
        aim->side = side;
        aim->side_samples = 0;
    }
}

static void update_angles(angle_aim_t *aim, aim_vector_t gyro)
{
    const aim_vector_t right = cross(aim->forward, aim->up);
    const float vertical = fmaxf(-1.0f, fminf(1.0f, dot(aim->shaft, aim->up)));
    const float x = dot(aim->shaft, aim->forward);
    const float y = dot(aim->shaft, right);
    aim->pitch = fmaxf(-90.0f, fminf(90.0f, asinf(vertical) * degrees_per_radian));
    // The horizontal projection is ill-conditioned near straight up.
    if (x * x + y * y >= 0.043f) {
        aim->azimuth = 90.0f + atan2f(y, x) * degrees_per_radian;
        update_column(aim);
    } else {
        aim->side_samples = 0;
    }
    const float heading = (aim->azimuth - 90.0f) * radians_per_degree;
    const aim_vector_t point = add(scale(aim->forward, cosf(heading)), scale(right, sinf(heading)));
    aim->pitch_rate = dot(gyro, cross(point, aim->up));
    const bool in_front = aim->azimuth >= 0.0f && aim->azimuth <= 180.0f;
    aim->note = aim->phase == AIM_ACTIVE && in_front ?
                angle_drum_note(90.0f + 60.0f * aim->side, aim->pitch) : 0;
}

static void track(angle_aim_t *aim, aim_vector_t accel, aim_vector_t gyro, float dt)
{
    gyro = add(gyro, scale(aim->gyro_bias, -1.0f));
    const float speed = sqrtf(dot(gyro, gyro));
    if (dt > 0.0f && speed > .001f) {
        // Integrate the inertial axes as seen in the sensor's rotating frame.
        const aim_vector_t rotation_axis = scale(gyro, 1.0f / speed);
        const float theta = speed * radians_per_degree * dt;
        const float c = cosf(theta);
        const float s = -sinf(theta);
        aim_vector_t axes[2] = {aim->up, aim->forward};
        for (unsigned i = 0; i < 2; ++i) {
            const aim_vector_t v = axes[i];
            axes[i] = add(add(scale(v, c), scale(cross(rotation_axis, v), s)),
                          scale(rotation_axis, dot(rotation_axis, v) * (1.0f - c)));
        }
        aim->up = axes[0];
        aim->forward = axes[1];
    }
    const float gravity = sqrtf(dot(accel, accel));
    // Estimate residual zero-rate error only while the stick is resting.
    if (speed < 1.5f && fabsf(gravity - 1.0f) < .035f && dt > 0.0f) {
        aim->still_seconds += dt;
        if (aim->still_seconds >= .6f) {
            aim->gyro_bias = add(aim->gyro_bias, scale(gyro, dt * .5f));
        }
    } else {
        aim->still_seconds = 0.0f;
    }
    if (speed < 30.0f && gravity >= .87f && gravity <= 1.13f) {
        // Only trust gravity during low dynamics. This corrects tilt, not heading.
        const float k = fminf(1.0f, 3.0f * dt);
        aim->up = add(scale(aim->up, 1.0f - k), scale(accel, k / gravity));
    }
    aim->up = unit(aim->up);
    aim->forward = unit(horizontal(aim->forward, aim->up));
    update_angles(aim, gyro);
}

static void finish_capture(angle_aim_t *aim, aim_vector_t up, aim_vector_t bias)
{
    if (aim->phase == AIM_CAPTURE_LEVEL) {
        aim->level_up = up;
        aim->gyro_bias = bias;
        aim->phase = AIM_WAIT_RAISED;
        return;
    }

    if (aim->phase == AIM_CAPTURE_RAISED) {
        const float cos_difference = dot(up, aim->level_up);
        // Aiming at 60 degrees leaves room for realistic hand-held variation.
        if (cos_difference > .8192f || cos_difference < .1736f) {
            aim->phase = AIM_WAIT_RAISED;
            aim->error = AIM_BAD_TILT;
            return;
        }
        aim->shaft = unit(horizontal(up, aim->level_up));
        bias = scale(add(aim->gyro_bias, bias), .5f);
    } else if (fabsf(dot(up, aim->shaft)) > .259f) {
        aim->phase = AIM_ACTIVE;
        aim->error = AIM_NOT_LEVEL;
        return;
    }

    aim->up = up;
    aim->forward = unit(horizontal(aim->shaft, up));
    aim->gyro_bias = bias;
    aim->azimuth = 90.0f;
    aim->side = 0;
    aim->side_samples = 0;
    aim->still_seconds = 0.0f;
    aim->phase = AIM_ACTIVE;
    update_angles(aim, (aim_vector_t){0});
}

bool angle_aim_update(angle_aim_t *aim, int64_t now_ms, aim_vector_t accel, aim_vector_t gyro)
{
    const int64_t elapsed = now_ms - aim->last_sample_ms;
    aim->last_sample_ms = now_ms;
    if (aim->phase == AIM_ACTIVE || aim->phase == AIM_RECENTER) {
        const float dt = elapsed > 0 && elapsed <= 60 ? (float)elapsed * .001f : 0.0f;
        track(aim, accel, gyro, dt);
    }
    if (aim->phase == AIM_OFF || aim->phase == AIM_ACTIVE || aim->phase == AIM_WAIT_RAISED) {
        return false;
    }
    if (now_ms >= aim->capture_deadline_ms) {
        aim->error = AIM_TIMEOUT;
        aim->phase = aim->phase == AIM_RECENTER ? AIM_ACTIVE :
                     aim->phase == AIM_CAPTURE_RAISED ? AIM_WAIT_RAISED : AIM_OFF;
        return true;
    }
    if (now_ms < aim->capture_after_ms) {
        return false;
    }
    const float gravity_squared = dot(accel, accel);
    if (gravity_squared < .80f || gravity_squared > 1.24f || dot(gyro, gyro) > 100.0f) {
        reset_capture(aim);
        return false;
    }
    const aim_vector_t up = unit(accel);
    if (aim->samples && (elapsed > 50 || dot(aim->capture_anchor, up) < .9976f)) {
        reset_capture(aim);
    }
    if (!aim->samples) {
        aim->capture_anchor = up;
        aim->captured_since_ms = now_ms;
    }
    aim->sum_up = add(aim->sum_up, up);
    aim->sum_gyro = add(aim->sum_gyro, gyro);
    ++aim->samples;
    if (aim->samples < 30 || now_ms - aim->captured_since_ms < 400) {
        return false;
    }
    finish_capture(aim, unit(aim->sum_up), scale(aim->sum_gyro, 1.0f / aim->samples));
    return true;
}
