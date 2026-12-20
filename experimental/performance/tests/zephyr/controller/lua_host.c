#include "device.h"
#include "policy_lua.h"
#include "scenario.h"

#include <lauxlib.h>
#include <stdio.h>

static bool run_pass(lua_State *state, const char *label)
{
    bool low_power = false;
    for (size_t i = 0; i < sizeof(scenario) / sizeof(scenario[0]); ++i) {
        const struct device_sample *sample = &scenario[i];
        device_begin_tick(sample);
        if (sample->low_power != low_power) {
            low_power = sample->low_power;
            if (!controller_lua_set_low_power(state, low_power)) {
                return false;
            }
        }
        if (!controller_lua_tick(state)) {
            return false;
        }
        const struct device_output result = device_get_output();
        printf("TRACE %s %zu %u %u %d\n", label, i, (unsigned int)result.fan,
               (unsigned int)result.fault, result.reported ? (int)result.report : -1);
    }
    return true;
}

int main(int argc, char **argv)
{
    char code[4096];
    if (argc != 2) {
        return 1;
    }
    FILE *file = fopen(argv[1], "rb");
    if (file == NULL) {
        return 1;
    }
    const size_t size = fread(code, 1, sizeof(code), file);
    const bool complete = feof(file) && !ferror(file);
    if (fclose(file) != 0 || !complete) {
        return 1;
    }
    lua_State *state = luaL_newstate();
    if (state == NULL) {
        return 1;
    }
    const bool ok = controller_lua_load(state, code, size) &&
                    run_pass(state, "first") && run_pass(state, "steady");
    lua_close(state);
    return ok ? 0 : 1;
}
