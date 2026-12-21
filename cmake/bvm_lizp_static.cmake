# Generate a standalone C header from explicit ordered Lizp sources:
#
#   bvm_lizp_static(<existing-target> OUT_DIR <directory> SOURCES <file>...)
#
# SOURCES is an ordered CMake list relative to the calling source directory
# and may contain repeats. Paths must be known at configure time.
# OUT_DIR is relative to the calling binary directory and belongs to one
# configuration. New output paths must also be distinct under case-folding
# and Unicode normalization. The target can privately include "lizp_generated.h".
# "lizp_combined.lizp" in the same directory is the inspectable replay input.
# This helper adds no BVM targets, includes or link dependencies.
include_guard(GLOBAL)
include("${CMAKE_CURRENT_LIST_DIR}/bvm_lizpc.cmake")
# Also flush stale records after reconfiguration disables the last static target.
_bvm_lizpc_schedule_commands()

function(bvm_lizp_static target)
    cmake_parse_arguments(PARSE_ARGV 1 arg "" "OUT_DIR" "SOURCES")
    if(arg_UNPARSED_ARGUMENTS OR arg_KEYWORDS_MISSING_VALUES OR NOT arg_OUT_DIR
       OR NOT arg_SOURCES OR NOT TARGET "${target}")
        message(FATAL_ERROR "bvm_lizp_static requires an existing target, OUT_DIR and SOURCES")
    endif()
    if(NOT Python3_EXECUTABLE)
        find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    endif()
    get_filename_component(BVM_ROOT "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
    if(TARGET "${target}_lizp_static")
        message(FATAL_ERROR "bvm_lizp_static requires a distinct target per configuration")
    endif()
    if(arg_SOURCES MATCHES "\\$<" OR arg_OUT_DIR MATCHES "\\$<" OR arg_OUT_DIR MATCHES ";")
        message(FATAL_ERROR "bvm_lizp_static requires concrete SOURCES and OUT_DIR at configure time")
    endif()
    # Treat a separately quoted CMake list like the equivalent expanded list.
    string(REPLACE "\\;" ";" source_list "${arg_SOURCES}")
    set(sources "")
    foreach(source IN LISTS source_list)
        if(source STREQUAL "")
            message(FATAL_ERROR "bvm_lizp_static SOURCES cannot contain an empty path")
        endif()
        if(NOT IS_ABSOLUTE "${source}")
            set(source "${CMAKE_CURRENT_SOURCE_DIR}/${source}")
        endif()
        list(APPEND sources "${source}")
    endforeach()
    set(driver "${BVM_ROOT}/tools/lizp_static_build.py")
    get_property(records GLOBAL PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS)
    set(previous "")
    foreach(record IN LISTS records)
        list(APPEND previous --previous "${record}")
    endforeach()
    # Preflight before CMake considers these paths generated (including clean).
    # Use the physical directory so aliases cannot acquire independent rules.
    execute_process(
        COMMAND "${Python3_EXECUTABLE}" -B "${driver}" --check-paths --out-dir "${arg_OUT_DIR}"
                ${previous} -- ${sources}
        WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
        RESULT_VARIABLE status OUTPUT_VARIABLE checked_dir ERROR_VARIABLE error)
    if(NOT status STREQUAL "0")
        message(FATAL_ERROR "bvm_lizp_static path check failed (${status}): ${error}")
    endif()
    string(JSON out_dir GET "${checked_dir}")

    _bvm_lizpc_json_string(json_directory "${CMAKE_CURRENT_BINARY_DIR}")
    _bvm_lizpc_json_string(json_output "${out_dir}")
    _bvm_lizpc_json_array(json_sources ${sources})
    set(record "{\"directory\": ${json_directory}, \"sources\": ${json_sources}, \"out_dir\": ${json_output}}")
    set_property(GLOBAL APPEND PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS "${record}")
    _bvm_lizpc_schedule_commands()

    # Make does not consider a changed command line a dependency. The shared
    # database is rewritten only when a record changes and holds just the
    # current ordered lists. A previous owner or spelling of an output
    # directory therefore cannot keep its old success stamp current.
    string(SHA256 identity "${out_dir}")
    set(rule "${CMAKE_BINARY_DIR}/CMakeFiles/lizp-static/${identity}")
    # Unlike file(GENERATE), the deferred database writer creates no rule directory.
    file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/CMakeFiles/lizp-static")
    set(combined "${out_dir}/lizp_combined.lizp")
    set(header "${out_dir}/lizp_generated.h")
    add_custom_command(
        OUTPUT "${rule}.stamp" "${combined}" "${header}"
        COMMAND "${Python3_EXECUTABLE}" -B "${driver}" --out-dir "${out_dir}" -- ${sources}
        COMMAND "${CMAKE_COMMAND}" -E touch "${rule}.stamp"
        DEPENDS ${sources} "${CMAKE_BINARY_DIR}/lizp_commands.json" "${driver}" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_custom_target("${target}_lizp_static" DEPENDS "${rule}.stamp" "${combined}" "${header}")
    add_dependencies("${target}" "${target}_lizp_static")
    target_include_directories("${target}" PRIVATE "${out_dir}")
endfunction()
