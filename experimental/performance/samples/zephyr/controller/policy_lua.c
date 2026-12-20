#include "device.h"
#include "policy_lua.h"

#include <lauxlib.h>

enum {
    SET_LOW_POWER = 1,
    FAULT_TICK,
    CLIMATE_TICK,
    REPORT_TICK,
};

static int sensor_failed(lua_State *state)
{
    lua_pushboolean(state, device_sensor_failed(NULL));
    return 1;
}

static int acknowledge(lua_State *state)
{
    lua_pushboolean(state, device_acknowledge(NULL));
    return 1;
}

static int set_fault(lua_State *state)
{
    luaL_checktype(state, 1, LUA_TBOOLEAN);
    device_set_fault(NULL, lua_toboolean(state, 1) != 0);
    return 0;
}

static int temperature(lua_State *state)
{
    lua_pushinteger(state, device_temperature(NULL));
    return 1;
}

static int fault(lua_State *state)
{
    lua_pushboolean(state, device_fault(NULL));
    return 1;
}

static int set_fan(lua_State *state)
{
    luaL_checktype(state, 1, LUA_TBOOLEAN);
    device_set_fan(NULL, lua_toboolean(state, 1) != 0);
    return 0;
}

static int status(lua_State *state)
{
    lua_pushinteger(state, device_status(NULL));
    return 1;
}

static int heartbeat(lua_State *state)
{
    lua_pushboolean(state, device_heartbeat(NULL));
    return 1;
}

static int publish(lua_State *state)
{
    const lua_Integer value = luaL_checkinteger(state, 1);
    if (value < 0 || value > 7) {
        return luaL_error(state, "invalid controller status");
    }
    device_report(NULL, (uint32_t)value);
    return 0;
}

bool controller_lua_load(lua_State *state, const char *code, size_t size)
{
    static const lua_CFunction device_calls[] = {
        sensor_failed, acknowledge, set_fault, temperature, fault, set_fan,
        status, heartbeat, publish,
    };
    enum { DEVICE_CALLS = sizeof(device_calls) / sizeof(device_calls[0]) };

    if (state == NULL || code == NULL || size == 0u || lua_gettop(state) != 0 ||
        !lua_checkstack(state, DEVICE_CALLS + 1)) {
        return false;
    }
    if (luaL_loadbufferx(state, code, size, "controller", "b") != LUA_OK) {
        lua_settop(state, 0);
        return false;
    }
    for (size_t i = 0; i < DEVICE_CALLS; ++i) {
        lua_pushcfunction(state, device_calls[i]);
    }
    if (lua_pcall(state, DEVICE_CALLS, REPORT_TICK, 0) != LUA_OK) {
        lua_settop(state, 0);
        return false;
    }
    for (int i = SET_LOW_POWER; i <= REPORT_TICK; ++i) {
        if (!lua_isfunction(state, i)) {
            lua_settop(state, 0);
            return false;
        }
    }
    return true;
}

static bool call_entry(lua_State *state, int argc)
{
    if (lua_pcall(state, argc, 0, 0) == LUA_OK) {
        return true;
    }
    lua_pop(state, 1);
    return false;
}

bool controller_lua_set_low_power(lua_State *state, bool enabled)
{
    lua_pushvalue(state, SET_LOW_POWER);
    lua_pushboolean(state, enabled);
    return call_entry(state, 1);
}

bool controller_lua_tick(lua_State *state)
{
    for (int i = FAULT_TICK; i <= REPORT_TICK; ++i) {
        lua_pushvalue(state, i);
        if (!call_entry(state, 0)) {
            return false;
        }
    }
    return true;
}
