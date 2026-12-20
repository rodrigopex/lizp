#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>
#include <zephyr/timing/timing.h>

#if !defined(CONFIG_BOARD_NRF52833DK_NRF52833) || !defined(CONFIG_CORTEX_M_DWT)
#error "Debounce screen requires the nRF52833 DK DWT"
#endif

#ifdef CONFIG_LUA
#include "policy_lua_bytecode.h"
#include <lauxlib.h>
#include <luaz_utils.h>
#include <zephyr/sys/sys_heap.h>

static struct sys_heap heap;
static uint8_t heap_memory[CONFIG_LUA_THREAD_HEAP_SIZE] __aligned(8);
static lua_State *lua;

static bool initialize(void)
{
    if (lua == NULL) {
        sys_heap_init(&heap, heap_memory, sizeof(heap_memory));
        lua = lua_newstate(lua_zephyr_allocator, &heap, 0);
    }
    return lua != NULL &&
        luaL_loadbufferx(lua, (const char *)policy_lua_bytecode, policy_lua_bytecode_len,
                         "debounce", "b") == LUA_OK &&
        lua_pcall(lua, 0, 1, 0) == LUA_OK && lua_isfunction(lua, 1);
}

static bool sample(uint32_t level, uint32_t *result)
{
    lua_pushvalue(lua, 1);
    lua_pushinteger(lua, (lua_Integer)level);
    if (lua_pcall(lua, 1, 1, 0) != LUA_OK || !lua_isinteger(lua, -1)) {
        return false;
    }
    const lua_Integer value = lua_tointeger(lua, -1);
    lua_pop(lua, 1);
    if (value < 0 || value > 1) {
        return false;
    }
    *result = (uint32_t)value;
    return true;
}

static bool finish(void)
{
    lua_pop(lua, 1);
    return true;
}
#else
#include "lz_vms.h"

static struct bvm_vm *vm;

static bool initialize(void)
{
    vm = LZ_VM_GET(debounce);
    return bvm_init(vm).status == BVM_OK;
}

static bool sample(uint32_t level, uint32_t *result)
{
    return bvm_vm_push_u32(vm, level) == BVM_OK &&
        bvm_vm_run(vm, BVM_CALL_THREAD) == BVM_OK &&
        bvm_vm_pop_u32(vm, result) == BVM_OK && *result <= 1u;
}

static bool finish(void)
{
    return bvm_vm_deinit(vm) == BVM_OK;
}
#endif

static const char *const traces[] = {
#include "traces.inc"
};
static char outputs[ARRAY_SIZE(traces)][65];
static uint64_t cycles;
static bool completed;
K_THREAD_STACK_DEFINE(policy_stack, 2048);
static struct k_thread worker;

static void replay(void *warm, void *unused1, void *unused2)
{
    (void)unused1;
    (void)unused2;
    cycles = 0u;
    for (size_t i = 0u; i < ARRAY_SIZE(traces); ++i) {
        /* Only cold first-use includes initialization. Each trace starts
         * with fresh policy state in both runtimes. */
        const bool cold = warm == NULL && i == 0u;
        if (!cold && !initialize()) {
            return;
        }
        timing_t start = timing_counter_get();
        if (cold && !initialize()) {
            return;
        }
        size_t j = 0u;
        for (; traces[i][j] != '\0'; ++j) {
            uint32_t result;
            if (j >= sizeof(outputs[i]) - 1u ||
                !sample((uint32_t)(traces[i][j] - '0'), &result)) {
                return;
            }
            outputs[i][j] = (char)('0' + result);
        }
        timing_t end = timing_counter_get();
        cycles += timing_cycles_get(&start, &end);
        outputs[i][j] = '\0';
        if (!finish()) {
            return;
        }
    }
    completed = cycles != 0u;
}

static bool run_pass(const char *label, bool warm)
{
    completed = false;
    k_tid_t thread = k_thread_create(&worker, policy_stack, K_THREAD_STACK_SIZEOF(policy_stack),
                                    replay, warm ? &warm : NULL, NULL, NULL,
                                    K_PRIO_PREEMPT(1), 0u, K_NO_WAIT);
    size_t unused;
    if (k_thread_join(thread, K_FOREVER) != 0 || !completed ||
        k_thread_stack_space_get(thread, &unused) != 0) {
        return false;
    }
    printk("CYCLES %s %" PRIu64 "\n", label, cycles);
    printk("STACK %s %zu/%zu\n", label, worker.stack_info.size - unused, worker.stack_info.size);
    for (size_t i = 0u; i < ARRAY_SIZE(traces); ++i) {
        printk("DEBOUNCE %s %zu %s\n", label, i, outputs[i]);
    }
    return true;
}

int main(void)
{
    timing_init();
    timing_start();
    printk("DWT HZ %" PRIu64 "\n", timing_freq_get());
    if (!run_pass("first", false) || !run_pass("steady", true)) {
        printk("DEBOUNCE FAILED\n");
        return 1;
    }
    timing_stop();
    printk("DEBOUNCE DONE\n");
    return 0;
}
