#include "heavy_workload.h"
#include "policy.h"
#include "heavy_lua_bytecode.h"

#include <lauxlib.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/sys_heap.h>
#include <luaz_utils.h>

_Static_assert(LUA_MAXINTEGER == INT32_MAX, "expected Lua Zephyr's 32-bit integer model");

static struct sys_heap heap;
static uint8_t heap_memory[CONFIG_LUA_THREAD_HEAP_SIZE] __aligned(8);
static lua_State *state;

static int publish(lua_State *lua)
{
    const int32_t job = (int32_t)luaL_checkinteger(lua, 1);
    const int32_t score = (int32_t)luaL_checkinteger(lua, 2);
    const int32_t letters = (int32_t)luaL_checkinteger(lua, 3);
    heavy_publish(NULL, job, score, letters);
    return 0;
}

static int even(lua_State *lua)
{
    lua_pushboolean(lua, heavy_even(NULL, (int32_t)luaL_checkinteger(lua, 1)));
    return 1;
}

static bool ensure_state(void)
{
    if (state != NULL) {
        return true;
    }
    sys_heap_init(&heap, heap_memory, sizeof(heap_memory));
    lua_State *lua = lua_newstate(lua_zephyr_allocator, &heap, 0);
    if (lua == NULL) {
        return false;
    }
    if (luaL_loadbufferx(lua, (const char *)heavy_lua_bytecode,
                         heavy_lua_bytecode_len, "heavy", "b") != LUA_OK) {
        lua_close(lua);
        return false;
    }
    lua_pushcfunction(lua, publish);
    lua_pushcfunction(lua, even);
    if (lua_pcall(lua, 2, 4, 0) != LUA_OK) {
        lua_close(lua);
        return false;
    }
    for (int i = 1; i <= 4; ++i) {
        if (!lua_isfunction(lua, i)) {
            lua_close(lua);
            return false;
        }
    }
    state = lua;
    return true;
}

bool heavy_run(enum heavy_entry entry)
{
    if (!ensure_state()) {
        return false;
    }
    lua_pushvalue(state, (int)entry + 1);
    if (lua_pcall(state, 0, 0, 0) != LUA_OK) {
        lua_pop(state, 1);
        return false;
    }
    return true;
}
