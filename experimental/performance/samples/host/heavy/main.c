#include "bvm_behavior_heavy.h"
#include "heavy_native.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

enum { JOBS = 10, TICKS_PER_JOB = 25 };

static int32_t reports;
static struct {
    int32_t job;
    int32_t result;
    int32_t letter_sum;
} last_report;

static void check(bool condition, const char *message)
{
    if (!condition) {
        fprintf(stderr, "%s\n", message);
        exit(EXIT_FAILURE);
    }
}

static void check_status(enum bvm_status status)
{
    if (status != BVM_OK) {
        fprintf(stderr, "BVM invocation failed: %d\n", (int)status);
        exit(EXIT_FAILURE);
    }
}

void heavy_publish(void *user, int32_t job, int32_t result, int32_t letter_sum)
{
    (void)user;
    last_report.job = job;
    last_report.result = result;
    last_report.letter_sum = letter_sum;
    ++reports;
}

static void check_report(int32_t job)
{
    /* Even scores add every weight. Odd scores subtract odd weights,
     * so each consecutive pair contributes exactly one score. */
    const int64_t score = INT64_C(41706) + job;
    const int64_t weight = job % 2 == 0 ? INT64_C(20100) : INT64_C(100);

    check(last_report.job == job, "Out-of-order report");
    check(last_report.result == score * (weight + 1) + 50, "Unexpected workload result");
    /* 50 ASCII letters, starting at B and wrapping from Z to A. */
    check(last_report.letter_sum == 3875, "Unexpected letter checksum");
}

static void ticks(int count)
{
    for (int tick = 0; tick < count; ++tick) {
        check_status(bvm_exec_inst(&bvm_behavior_heavy, BVM_CALL_THREAD));
    }
}

static void command(uint32_t entry)
{
    check_status(bvm_exec_inst_entry(&bvm_behavior_heavy, BVM_CALL_THREAD, entry));
}

static void run_jobs(void)
{
    for (int32_t job = 0; job < JOBS; ++job) {
        ticks(TICKS_PER_JOB - 1);
        check(reports == job, "Job completed before its final tick");
        ticks(1);
        check(reports == job + 1, "Job did not complete on its final tick");
        check_report(job);
        printf("job=%" PRId32 " result=%" PRId32 " letter-sum=%" PRId32 "\n",
               job, last_report.result, last_report.letter_sum);
    }
}

#ifdef BVM_HEAVY_PROFILE_STEADY
void __llvm_profile_reset_counters(void);

int main(void)
{
    /* Match the board's steady replay: complete a pass, then reset outside
     * the region being profiled. Only the next 250 tick entries are counted. */
    run_jobs();
    command(BVM_BEHAVIOR_HEAVY_ENTRY_RESET);
    reports = 0;
    __llvm_profile_reset_counters();
    run_jobs();
    return EXIT_SUCCESS;
}
#else
int main(void)
{
    /* Pause in the middle of a job and verify the original release tick. */
    ticks(7);
    command(BVM_BEHAVIOR_HEAVY_ENTRY_PAUSE);
    ticks(2 * TICKS_PER_JOB);
    check(reports == 0, "Paused job advanced");
    command(BVM_BEHAVIOR_HEAVY_ENTRY_RESUME);
    ticks(TICKS_PER_JOB - 8);
    check(reports == 0, "Job completed before its final tick");
    ticks(1);
    check(reports == 1, "Job did not complete on its final tick");
    check_report(0);

    /* Reset with progress and a pause pending, then run all ten jobs. */
    ticks(8);
    command(BVM_BEHAVIOR_HEAVY_ENTRY_PAUSE);
    command(BVM_BEHAVIOR_HEAVY_ENTRY_RESET);
    reports = 0;
    run_jobs();
    ticks(TICKS_PER_JOB);
    check(reports == JOBS, "Finished workload kept running");

    command(BVM_BEHAVIOR_HEAVY_ENTRY_RESET);
    reports = 0;
    ticks(TICKS_PER_JOB);
    check(reports == 1, "Reset after completion did not restart the workload");
    check_report(0);

    puts("Heavy workload, pause/resume, and reset passed");
    return EXIT_SUCCESS;
}
#endif
