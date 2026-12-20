cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(sampling_holdout)

get_filename_component(root "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
set(component "${root}/tests/fixtures/native_setup")
option(SAMPLING_BVM "Run the ordinary independently verified Lizp policy" ON)
target_sources(app PRIVATE main.c "${component}/sampling.c")
target_include_directories(app PRIVATE "${root}/core" "${component}" "${CMAKE_CURRENT_SOURCE_DIR}")

if(CONFIG_LUA)
    if(SAMPLING_BVM)
        message(FATAL_ERROR "Set SAMPLING_BVM=OFF for the Lua build")
    endif()
    luaz_add_bytecode_file(policy.lua)
    target_sources(app PRIVATE policy_lua.c)
elseif(SAMPLING_BVM)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    set(BVM_ROOT "${root}")
    include("${root}/cmake/bvm_lizpc_depends.cmake")
    set(generated "${CMAKE_CURRENT_BINARY_DIR}/generated")
    set(outputs "${generated}/package.inc" "${generated}/bvm_manifest.c"
        "${generated}/bvm_manifest.h")
    add_custom_command(OUTPUT ${outputs}
        BYPRODUCTS "${generated}/package.bvmp" "${generated}/resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${root}/tools/lizpc"
            "${CMAKE_CURRENT_SOURCE_DIR}/policy.lizp" --emit package
            --declarations bench.h --out-dir "${generated}"
        DEPENDS policy.lizp bench.h ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_custom_target(sampling_package DEPENDS ${outputs})
    add_dependencies(app sampling_package)
    target_compile_definitions(app PRIVATE SAMPLING_BVM)
    target_include_directories(app PRIVATE "${generated}")
    target_sources(app PRIVATE policy_bvm.c "${generated}/bvm_manifest.c"
        "${component}/runtime.c" "${root}/core/bvm.c" "${root}/core/bvm_package.c"
        "${root}/core/bvm_package_flow.c" "${root}/core/bvm_sha256.c")
else()
    target_sources(app PRIVATE policy_c.c)
endif()
