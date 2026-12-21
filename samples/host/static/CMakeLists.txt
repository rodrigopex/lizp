cmake_minimum_required(VERSION 3.20)

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(lizp_static_provisioning_sample LANGUAGES C)
    set(CMAKE_C_STANDARD 11)
    set(CMAKE_C_STANDARD_REQUIRED ON)
    set(CMAKE_C_EXTENSIONS OFF)
endif()

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_LIST_DIR}/../../.." ABSOLUTE)
include("${BVM_ROOT}/cmake/bvm_lizp_static.cmake")

add_executable(lizp_static_provisioning_sample main.c provisioning.c)
bvm_lizp_static(lizp_static_provisioning_sample
    OUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated"
    SOURCES schema.lizp application.lizp)

enable_testing()
add_test(NAME lizp_static_provisioning_sample COMMAND lizp_static_provisioning_sample)
