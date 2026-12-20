#include "policy.h"
#include "policy_lua.h"

#include "controller_lua_bytecode.h"

#include <zephyr/kernel.h>
#include <zephyr/sys/sys_heap.h>
#include <luaz_utils.h>

/* This comparator uses the benchmark's policy thread, not a Lua thread. */
static struct sys_heap heap;
static uint8_t heap_memory[CONFIG_LUA_THREAD_HEAP_SIZE] __aligned(8);
static lua_State *state;

static bool ensure_state(void)
{
    if (state != NULL) {
        return true;
    }
    sys_heap_init(&heap, heap_memory, sizeof(heap_memory));
    lua_State *fresh = lua_newstate(lua_zephyr_allocator, &heap, 0);
    if (fresh == NULL) {
        return false;
    }
    if (!controller_lua_load(fresh, (const char *)controller_lua_bytecode,
                             controller_lua_bytecode_len)) {
        lua_close(fresh);
        return false;
    }
    state = fresh;
    return true;
}

bool policy_set_low_power(bool enabled)
{
    return ensure_state() && controller_lua_set_low_power(state, enabled);
}

bool policy_tick(void)
{
    return ensure_state() && controller_lua_tick(state);
}
