cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(bvm_scalar_setup)

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
set(GENERATED "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(SETUP_FIXTURE "${BVM_ROOT}/tests/fixtures/native_setup")
include("${BVM_ROOT}/cmake/bvm_lizpc.cmake")

function(generate_setup source output_dir)
    bvm_lizpc(
        OUTPUT "${output_dir}/package.bvmp" "${output_dir}/package.inc"
               "${output_dir}/resources.json" "${output_dir}/bvm_manifest.h"
               "${output_dir}/bvm_manifest.c"
        ARGS "${source}" --emit package
             --declarations sampling.h --out-dir "${output_dir}"
        INPUTS "${source}"
        DEPENDS "${SETUP_FIXTURE}/sampling.h" "${BVM_ROOT}/spec/package-v1.md"
        WORKING_DIRECTORY "${BVM_ROOT}")
endfunction()

generate_setup("${SETUP_FIXTURE}/setup.lizp" "${GENERATED}")
generate_setup("${CMAKE_CURRENT_SOURCE_DIR}/rejected-threshold.lizp"
               "${GENERATED}/rejected-threshold")
add_custom_target(bvm_setup_artifacts
    DEPENDS "${GENERATED}/bvm_manifest.c" "${GENERATED}/bvm_manifest.h"
            "${GENERATED}/package.inc" "${GENERATED}/rejected-threshold/package.inc")
add_dependencies(app bvm_setup_artifacts)

target_sources(app PRIVATE
    "${BVM_ROOT}/core/bvm.c"
    "${BVM_ROOT}/core/bvm_package.c"
    "${BVM_ROOT}/core/bvm_package_flow.c"
    "${BVM_ROOT}/core/bvm_sha256.c"
    "${SETUP_FIXTURE}/sampling.c"
    "${SETUP_FIXTURE}/runtime.c"
    "${GENERATED}/bvm_manifest.c"
    src/main.c)
target_include_directories(app PRIVATE
    "${BVM_ROOT}/core"
    "${SETUP_FIXTURE}"
    "${GENERATED}")
target_compile_options(app PRIVATE
    -Wstrict-prototypes -Werror=strict-prototypes -Werror=old-style-definition)
