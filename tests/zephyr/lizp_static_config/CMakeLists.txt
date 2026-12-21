cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lizp_static_config)

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
set(SAMPLE_DIR "${BVM_ROOT}/samples/host/static")
include("${BVM_ROOT}/cmake/bvm_lizp_static.cmake")

bvm_lizp_static(app
    OUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated"
    SOURCES "${SAMPLE_DIR}/schema.lizp" "${SAMPLE_DIR}/application.lizp")
target_sources(app PRIVATE src/main.c "${SAMPLE_DIR}/provisioning.c")
target_include_directories(app PRIVATE "${SAMPLE_DIR}")
