cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(bvm_mul_push_probe)

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
include("${BVM_ROOT}/samples/zephyr/behavior.cmake")
include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
bvm_sample_runtime()
target_compile_definitions(app PRIVATE BVM_ENABLE_ADD_EXPERIMENT)
find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
option(MUL_PUSH_MIXED "Use the private slot/stack multiplication fixture" OFF)
set(mode stack)
if(MUL_PUSH_MIXED)
    set(mode mixed)
endif()
set(out "${CMAKE_CURRENT_BINARY_DIR}/fixture")
add_custom_command(
    OUTPUT "${out}/bvm_manifest.c" "${out}/bvm_behavior_mul_probe.h"
    BYPRODUCTS "${out}/bvm_manifest.h" "${out}/package.inc"
        "${out}/package.bvmp" "${out}/resources.json"
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/fixture.py" "${out}" "${mode}"
    DEPENDS fixture.py bindings.h ${BVM_LIZPC_DEPENDS}
    VERBATIM)
add_custom_target(mul_push_fixture DEPENDS "${out}/bvm_manifest.c" "${out}/bvm_behavior_mul_probe.h")
add_dependencies(app mul_push_fixture)
target_include_directories(app PRIVATE "${out}")
target_sources(app PRIVATE "${out}/bvm_manifest.c")
