cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(bvm_cost_probe)

option(BVM_COST_PROBE_STD "Use shared std arithmetic wrappers in the paired probe" OFF)
option(BVM_COST_PROBE_STD_INLINE "Inline the checked frame helpers in std wrappers" OFF)
if(BVM_COST_PROBE_STD_INLINE AND NOT BVM_COST_PROBE_STD)
    message(FATAL_ERROR "BVM_COST_PROBE_STD_INLINE requires BVM_COST_PROBE_STD")
endif()

set(root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")
include("${root}/samples/zephyr/behavior.cmake")
bvm_sample_runtime()
find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
set(fixture "${CMAKE_CURRENT_BINARY_DIR}/fixture")
set(mode verified)
if(CONFIG_BVM_TRUSTED_EMBEDDED)
    set(mode trusted)
endif()
file(GLOB fixture_tools CONFIGURE_DEPENDS "${root}/frontends/lizp/*.py")
add_custom_command(
    OUTPUT "${fixture}/bvm_manifest.c" "${fixture}/bvm_behavior_cost_probe.h"
    BYPRODUCTS "${fixture}/bvm_manifest.h" "${fixture}/package.inc"
        "${fixture}/package.bvmp" "${fixture}/resources.json"
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/fixture.py" "${fixture}" "${mode}"
    DEPENDS fixture.py bindings.h ${fixture_tools} "${root}/tools/bvm_asm.py"
        "${root}/tools/bvm_package.py" "${root}/spec/isa-v0.json"
    VERBATIM)
add_custom_target(cost_probe_fixture DEPENDS "${fixture}/bvm_manifest.c" "${fixture}/bvm_behavior_cost_probe.h")
add_dependencies(app cost_probe_fixture)
target_include_directories(app PRIVATE "${fixture}" "${root}/samples/host/heavy")
target_sources(app PRIVATE "${fixture}/bvm_manifest.c")
if(BVM_COST_PROBE_STD)
    target_include_directories(app PRIVATE "${root}/libraries/std")
    target_compile_definitions(app PRIVATE BVM_COST_PROBE_STD)
    if(BVM_COST_PROBE_STD_INLINE)
        set_source_files_properties("${fixture}/bvm_manifest.c" PROPERTIES
            COMPILE_DEFINITIONS BVM_STD_INLINE_FRAME)
    endif()
else()
    target_sources(app PRIVATE "${root}/samples/host/heavy/heavy_native.c")
endif()
