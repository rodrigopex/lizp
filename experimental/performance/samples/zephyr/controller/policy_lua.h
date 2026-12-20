#ifndef CONTROLLER_POLICY_LUA_H
#define CONTROLLER_POLICY_LUA_H

#include <stdbool.h>
#include <stddef.h>

#include <lua.h>

/* Single caller, dedicated Lua state. Load on an empty stack. On success
 * the state keeps four entry closures on the stack until the caller closes it. */
bool controller_lua_load(lua_State *state, const char *code, size_t size);
bool controller_lua_set_low_power(lua_State *state, bool enabled);
bool controller_lua_tick(lua_State *state);

#endif
