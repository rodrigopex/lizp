#include "heavy_workload.h"
#include "policy.h"

#include <stddef.h>

static int32_t job, cursor, score, weighted_sum, letter, letter_sum;
static bool paused, reducing;

static void clear_job(void)
{
    cursor = score = weighted_sum = letter = letter_sum = 0;
    reducing = false;
}

static void tick(void)
{
    if (paused || job >= 10) {
        return;
    }
    /* The fixed ten-job scenario keeps intermediates within int32_t. */
    if (!reducing) {
        for (int i = 0; i < 10; ++i) {
            ++cursor;
            score += cursor * cursor - cursor;
            letter = letter == 25 ? 0 : letter + 1;
            letter_sum += 65 + letter;
        }
        if (cursor == 50) {
            score += 56 + job;
            cursor = 0;
            reducing = true;
        }
    } else {
        for (int i = 0; i < 10; ++i) {
            const int32_t value = ++cursor * score;
            weighted_sum = heavy_even(NULL, value) ? weighted_sum + value : weighted_sum - value;
        }
        if (cursor == 200) {
            heavy_publish(NULL, job, score + weighted_sum + 50, letter_sum);
            ++job;
            clear_job();
        }
    }
}

bool heavy_run(enum heavy_entry entry)
{
    switch (entry) {
    case HEAVY_TICK:
        tick();
        return true;
    case HEAVY_PAUSE:
        paused = true;
        return true;
    case HEAVY_RESUME:
        paused = false;
        return true;
    case HEAVY_RESET:
        job = 0;
        paused = false;
        clear_job();
        return true;
    }
    return false;
}
