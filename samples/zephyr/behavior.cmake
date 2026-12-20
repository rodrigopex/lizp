include("${CMAKE_CURRENT_LIST_DIR}/../../cmake/bvm_lizpc.cmake")

# Link the runtime once, independently of the number of behaviors.
function(bvm_sample_runtime)
    get_filename_component(root "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../.." ABSOLUTE)
    target_sources(app PRIVATE main.c "${root}/core/bvm.c" "${root}/core/bvm_behavior.c")
    if(CONFIG_BVM_TRUSTED_EMBEDDED)
        target_compile_definitions(app PRIVATE BVM_TRUSTED_EMBEDDED)
    else()
        target_sources(app PRIVATE "${root}/core/bvm_package.c"
            "${root}/core/bvm_package_flow.c" "${root}/core/bvm_sha256.c")
    endif()
    target_include_directories(app PRIVATE "${root}/core" "${CMAKE_CURRENT_SOURCE_DIR}")
endfunction()

option(BVM_TRIM_DISCARDED_RELOADS "Omit unused assignment readbacks" OFF)

# Build one Lizp behavior with declaration-based trust or explicit verified grants.
function(bvm_sample_behavior name declarations)
    get_filename_component(root "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../.." ABSOLUTE)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    set(generated "${CMAKE_CURRENT_BINARY_DIR}/generated/${name}")
    set(source "${CMAKE_CURRENT_SOURCE_DIR}/${name}.lizp")
    set(instance "bvm_behavior_${name}")
    set(grants)
    foreach(id IN LISTS ARGN)
        list(APPEND grants --grant "${id}")
    endforeach()
    set(deployment)
    if(CONFIG_BVM_TRUSTED_EMBEDDED)
        set(deployment --trusted-embedded)
    endif()
    if(BVM_TRIM_DISCARDED_RELOADS)
        list(APPEND deployment --trim-discarded-reloads)
    endif()
    set(outputs "${generated}/bvm_manifest.c" "${generated}/bvm_manifest.h"
        "${generated}/package.inc" "${generated}/${instance}.h")
    bvm_lizpc(
        OUTPUT ${outputs}
        BYPRODUCTS "${generated}/package.bvmp" "${generated}/resources.json"
        ARGS "${source}" --out-dir "${generated}" --declarations "${declarations}"
             --embedded-instance "${instance}" ${deployment} ${grants}
        INPUTS "${source}"
        DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/${declarations}"
        WORKING_DIRECTORY "${root}")
    add_custom_target(bvm_sample_${name}_artifacts DEPENDS ${outputs})
    add_dependencies(app bvm_sample_${name}_artifacts)
    target_sources(app PRIVATE "${generated}/bvm_manifest.c")
    target_include_directories(app PRIVATE "${generated}")
endfunction()
