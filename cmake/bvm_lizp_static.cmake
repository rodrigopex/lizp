# Generate a standalone C header from explicit ordered Lizp sources:
#
#   bvm_lizp_static(<existing-target> OUT_DIR <directory> SOURCES <file>...
#                   [KCONFIG <snapshot>] [TIER builtins|templates|programmable] [NO_PRELUDE])
#
# SOURCES is an ordered CMake list relative to the calling source directory
# and may contain repeats. Paths must be known at configure time.
# OUT_DIR is relative to the calling binary directory and belongs to one
# configuration. KCONFIG is relative to the calling binary directory.
# New output paths must also be distinct under case-folding
# and Unicode normalization. The target can privately include "lizp_generated.h".
# "lizp_combined.lizp" in the same directory is the inspectable replay input.
# This helper adds no BVM targets, includes or link dependencies.
include_guard(GLOBAL)
include("${CMAKE_CURRENT_LIST_DIR}/bvm_lizpc.cmake")
# Also flush stale records after reconfiguration disables the last static target.
_bvm_lizpc_schedule_commands()

function(bvm_lizp_static target)
    cmake_parse_arguments(PARSE_ARGV 1 _bvm_static "NO_PRELUDE" "OUT_DIR" "SOURCES;KCONFIG;TIER")
    if(DEFINED _bvm_static_UNPARSED_ARGUMENTS OR DEFINED _bvm_static_KEYWORDS_MISSING_VALUES
       OR "${_bvm_static_OUT_DIR}" STREQUAL "" OR "${_bvm_static_SOURCES}" STREQUAL ""
       OR NOT TARGET "${target}")
        message(FATAL_ERROR "bvm_lizp_static requires an existing target, OUT_DIR and SOURCES")
    endif()
    if(NOT Python3_EXECUTABLE)
        find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    endif()
    get_filename_component(BVM_ROOT "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
    if(TARGET "${target}_lizp_static")
        if(_bvm_lizp_zephyr_composition)
            message(FATAL_ERROR "CONFIG_LIZP_STATIC and explicit bvm_lizp_static(app ...) cannot be combined")
        endif()
        message(FATAL_ERROR "bvm_lizp_static requires a distinct target per configuration")
    endif()
    if(_bvm_static_SOURCES MATCHES "\\$<" OR _bvm_static_OUT_DIR MATCHES "\\$<|;")
        message(FATAL_ERROR "bvm_lizp_static requires concrete SOURCES and OUT_DIR at configure time")
    endif()
    # Treat a separately quoted CMake list like the equivalent expanded list.
    string(REPLACE "\\;" ";" source_list "${_bvm_static_SOURCES}")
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
    set(snapshot_args "")
    set(snapshot "")
    if(DEFINED _bvm_static_KCONFIG)
        list(LENGTH _bvm_static_KCONFIG count)
        if(NOT count EQUAL 1 OR _bvm_static_KCONFIG MATCHES "\\$<|;|[\r\n]" OR _bvm_static_KCONFIG STREQUAL "")
            message(FATAL_ERROR "bvm_lizp_static KCONFIG requires exactly one concrete snapshot path")
        endif()
        if(IS_ABSOLUTE "${_bvm_static_KCONFIG}")
            set(snapshot "${_bvm_static_KCONFIG}")
        else()
            set(snapshot "${CMAKE_CURRENT_BINARY_DIR}/${_bvm_static_KCONFIG}")
        endif()
        set(snapshot_args --kconfig "${snapshot}")
    endif()
    set(tier builtins)
    # For absent keywords cmake_parse_arguments unsets the local variable.
    # Examine the same arguments as PARSE_ARGV, excluding the target name
    # and not splitting quoted lists. Never consult an inherited tier.
    set(tier_supplied FALSE)
    math(EXPR last_arg "${ARGC} - 1")
    foreach(index RANGE 1 ${last_arg})
        if("${ARGV${index}}" STREQUAL "TIER")
            set(tier_supplied TRUE)
            break()
        endif()
    endforeach()
    if(tier_supplied)
        if(NOT _bvm_static_TIER MATCHES "^(builtins|templates|programmable)$")
            message(FATAL_ERROR "bvm_lizp_static TIER requires builtins, templates or programmable")
        endif()
        set(tier "${_bvm_static_TIER}")
    endif()
    if(_bvm_static_NO_PRELUDE)
        _bvm_lizpc_prelude(prelude_revision prelude_paths --no-prelude)
        set(macro_args --tier "${tier}" --no-prelude)
        set(prelude_record ", \"prelude\": false")
    else()
        _bvm_lizpc_prelude(prelude_revision prelude_paths)
        set(macro_args --tier "${tier}" --prelude-revision "${prelude_revision}")
        set(prelude_record ", \"prelude\": true, \"prelude_revision\": \"${prelude_revision}\"")
    endif()
    set(zephyr_args "")
    if(_bvm_lizp_zephyr_composition)
        set(zephyr_args --zephyr-entry)
        get_property(protected GLOBAL PROPERTY _BVM_LIZPC_PROTECTED_PATHS)
        list(REMOVE_DUPLICATES protected)
        foreach(path IN LISTS protected)
            list(APPEND zephyr_args --protect "${path}")
        endforeach()
    endif()
    set(driver "${BVM_ROOT}/tools/lizp_static_build.py")
    get_property(records GLOBAL PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS)
    set(previous "")
    foreach(record IN LISTS records)
        list(APPEND previous --previous "${record}")
    endforeach()
    # Preflight before CMake considers these paths generated (including clean).
    # Use the physical directory so aliases cannot acquire independent rules.
    execute_process(
        COMMAND "${Python3_EXECUTABLE}" -B "${driver}" --check-paths --out-dir "${_bvm_static_OUT_DIR}"
                ${snapshot_args} ${macro_args} ${zephyr_args} ${previous} -- ${sources}
        WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
        RESULT_VARIABLE status OUTPUT_VARIABLE checked_dir ERROR_VARIABLE error)
    if(NOT status STREQUAL "0")
        message(FATAL_ERROR "bvm_lizp_static path check failed (${status}): ${error}")
    endif()
    string(JSON out_dir GET "${checked_dir}")

    _bvm_lizpc_json_string(json_directory "${CMAKE_CURRENT_BINARY_DIR}")
    _bvm_lizpc_json_string(json_output "${out_dir}")
    _bvm_lizpc_json_array(json_sources ${sources})
    set(record "{\"directory\": ${json_directory}, \"sources\": ${json_sources}, \"out_dir\": ${json_output}")
    if(NOT "${snapshot}" STREQUAL "")
        _bvm_lizpc_json_string(json_snapshot "${snapshot}")
        string(APPEND record ", \"kconfig\": ${json_snapshot}")
    endif()
    string(APPEND record ", \"tier\": \"${tier}\"${prelude_record}}")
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
        COMMAND "${Python3_EXECUTABLE}" -B "${driver}" --out-dir "${out_dir}" ${snapshot_args} ${macro_args} -- ${sources}
        COMMAND "${CMAKE_COMMAND}" -E touch "${rule}.stamp"
        DEPENDS ${sources} ${snapshot} "${CMAKE_BINARY_DIR}/lizp_commands.json" "${driver}"
                ${BVM_LIZPC_DEPENDS} ${prelude_paths}
        VERBATIM)
    add_custom_target("${target}_lizp_static" DEPENDS "${rule}.stamp" "${combined}" "${header}")
    add_dependencies("${target}" "${target}_lizp_static")
    target_include_directories("${target}" PRIVATE "${out_dir}")
endfunction()
