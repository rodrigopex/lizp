cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(debounce_screen)

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
option(DEBOUNCE_INLINE_FRAME "Inline the private std frame accessors" OFF)
set(generated "${CMAKE_CURRENT_BINARY_DIR}/generated")
add_custom_command(OUTPUT "${generated}/traces.inc"
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/emit_traces.py"
            "${generated}/traces.inc"
    DEPENDS check.py emit_traces.py VERBATIM)
target_sources(app PRIVATE board.c "${generated}/traces.inc")
target_include_directories(app PRIVATE "${generated}")

if(CONFIG_LUA)
    if(DEBOUNCE_INLINE_FRAME)
        message(FATAL_ERROR "Frame inlining only applies to BVM")
    endif()
    luaz_add_bytecode_file(policy.lua)
else()
    set(outputs "${generated}/bvm_machine_debounce.c" "${generated}/lz_vms.h")
    add_custom_command(OUTPUT ${outputs}
        COMMAND "${Python3_EXECUTABLE}" -B "${BVM_ROOT}/tools/lizpc"
                "${CMAKE_CURRENT_SOURCE_DIR}/machine.lizp" --emit vm --declarations bvm.h
                --trait "${CMAKE_CURRENT_SOURCE_DIR}/trait.lizp"
                --behavior-source "${CMAKE_CURRENT_SOURCE_DIR}/policy.lizp" --out-dir "${generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${BVM_ROOT}/tools/lizpc"
                "${CMAKE_CURRENT_SOURCE_DIR}/machine.lizp" --emit vm-access --out-dir "${generated}"
        DEPENDS machine.lizp trait.lizp policy.lizp ${BVM_LIZPC_DEPENDS} VERBATIM)
    if(DEBOUNCE_INLINE_FRAME)
        set_source_files_properties("${generated}/bvm_machine_debounce.c" PROPERTIES
            COMPILE_DEFINITIONS BVM_STD_INLINE_FRAME)
    endif()
    target_sources(app PRIVATE ${outputs} "${BVM_ROOT}/core/bvm.c"
        "${BVM_ROOT}/core/bvm_package.c" "${BVM_ROOT}/core/bvm_package_flow.c"
        "${BVM_ROOT}/core/bvm_sha256.c" "${BVM_ROOT}/core/bvm_vm.c")
    target_include_directories(app PRIVATE "${BVM_ROOT}/core" "${BVM_ROOT}/libraries/std")
endif()
