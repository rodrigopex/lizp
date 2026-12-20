#include "bench.h"
#include "policy_lua_bytecode.h"

#include <lauxlib.h>
#include <luaz_utils.h>
#include <zephyr/sys/sys_heap.h>

_Static_assert(LUA_MAXINTEGER == INT32_MAX, "expected 32-bit Lua integers");

static struct sys_heap heap;
static uint8_t heap_backing[CONFIG_LUA_THREAD_HEAP_SIZE] __aligned(8);
static lua_State *state;

static int period(lua_State *lua)
{
    const lua_Integer value = luaL_checkinteger(lua, 1);
    if (value < 0) {
        return luaL_argerror(lua, 1, "expected nonnegative period");
    }
    lua_pushinteger(lua, bench_period(NULL, (uint32_t)value));
    return 1;
}

static int threshold(lua_State *lua)
{
    lua_pushinteger(lua, bench_threshold(NULL, (int32_t)luaL_checkinteger(lua, 1)));
    return 1;
}

static int start(lua_State *lua)
{
    lua_pushinteger(lua, bench_start(NULL));
    return 1;
}

static bool initialize(void)
{
    sys_heap_init(&heap, heap_backing, sizeof(heap_backing));
    lua_State *lua = lua_newstate(lua_zephyr_allocator, &heap, 0);
    if (lua == NULL) {
        return false;
    }
    if (luaL_loadbufferx(lua, (const char *)policy_lua_bytecode,
                         policy_lua_bytecode_len, "sampling", "b") != LUA_OK) {
        lua_close(lua);
        return false;
    }
    lua_pushcfunction(lua, period);
    lua_pushcfunction(lua, threshold);
    lua_pushcfunction(lua, start);
    if (lua_pcall(lua, 3, STEP_COUNT, 0) != LUA_OK) {
        lua_close(lua);
        return false;
    }
    for (int i = 1; i <= STEP_COUNT; ++i) {
        if (!lua_isfunction(lua, i)) {
            lua_close(lua);
            return false;
        }
    }
    state = lua;
    return true;
}

bool bench_run(enum sampling_step step, int32_t *status)
{
    if (state == NULL && !initialize()) {
        return false;
    }
    lua_pushvalue(state, (int)step + 1);
    if (lua_pcall(state, 0, 1, 0) != LUA_OK || !lua_isinteger(state, -1)) {
        lua_pop(state, 1);
        return false;
    }
    *status = (int32_t)lua_tointeger(state, -1);
    lua_pop(state, 1);
    return true;
}
