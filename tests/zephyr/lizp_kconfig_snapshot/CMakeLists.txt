cmake_minimum_required(VERSION 3.20.0)
if(DEFINED ENV{LIZP_CP5_TEST_SOURCE_LIST_ALIAS})
    file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/zephyr/kconfig")
    file(CREATE_LINK
        "${CMAKE_BINARY_DIR}/lizp-static/lizp_kconfig.json"
        "${CMAKE_BINARY_DIR}/zephyr/kconfig/sources.txt"
        SYMBOLIC)
endif()
if(DEFINED ENV{LIZP_CP5_TEST_FRAGMENT_ALIAS})
    file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/lizp-static")
    file(WRITE
        "${CMAKE_BINARY_DIR}/lizp-static/lizp_kconfig.json"
        "CONFIG_LIZP_STATIC=y\nCONFIG_CP5_FRAGMENT_PROBE=y\n")
    file(CREATE_LINK
        "${CMAKE_BINARY_DIR}/lizp-static/lizp_kconfig.json"
        "${CMAKE_BINARY_DIR}/cp5-fragment.conf"
        SYMBOLIC)
    set(CONF_FILE "${CMAKE_BINARY_DIR}/cp5-fragment.conf")
endif()
if(LIZP_CP5_TEST_CACHED_FRAGMENT_SETUP)
    file(MAKE_DIRECTORY
        "${CMAKE_BINARY_DIR}/cp5-inputs"
        "${CMAKE_BINARY_DIR}/cp5-inputs/base")
    set(_cp5_cached_fragment "${CMAKE_BINARY_DIR}/cp5-inputs/lizp_kconfig.json")
    file(WRITE "${_cp5_cached_fragment}" "CONFIG_LIZP_STATIC=y\nCONFIG_CP5_FRAGMENT_PROBE=y\n")
    file(CREATE_LINK
        "${CMAKE_BINARY_DIR}/cp5-inputs/base"
        "${CMAKE_BINARY_DIR}/cp5-inputs/via"
        SYMBOLIC)
    set(CONF_FILE "${CMAKE_BINARY_DIR}/cp5-inputs/via/../lizp_kconfig.json")
endif()
if(LIZP_CP5_TEST_CACHED_FRAGMENT_ALIAS)
    set(_cp5_cached_fragment "${CMAKE_BINARY_DIR}/cp5-inputs/lizp_kconfig.json")
    file(MAKE_DIRECTORY
        "${CMAKE_BINARY_DIR}/cp5-inputs"
        "${CMAKE_BINARY_DIR}/lizp-static/child")
    file(RENAME "${_cp5_cached_fragment}"
        "${CMAKE_BINARY_DIR}/lizp-static/lizp_kconfig.json"
        RESULT _cp5_move_result)
    if(NOT "${_cp5_move_result}" STREQUAL "0")
        message(FATAL_ERROR "could not prepare cached fragment alias fixture")
    endif()
    file(REMOVE "${CMAKE_BINARY_DIR}/cp5-inputs/via")
    file(CREATE_LINK
        "${CMAKE_BINARY_DIR}/lizp-static/child"
        "${CMAKE_BINARY_DIR}/cp5-inputs/via"
        SYMBOLIC)
    set(CONF_FILE "${CMAKE_BINARY_DIR}/cp5-inputs/via/../lizp_kconfig.json")
endif()
if(DEFINED ENV{LIZP_CP5_TEST_DISABLE_STATIC})
    file(WRITE "${CMAKE_BINARY_DIR}/cp5-disabled.conf" "CONFIG_LIZP_STATIC=n\n")
    set(CONF_FILE "${CMAKE_BINARY_DIR}/cp5-disabled.conf")
endif()
if(DEFINED ENV{LIZP_CP5_TEST_CMAKE_REDACT})
    string(CONCAT LIZP_KCONFIG_REDACT "$ENV{LIZP_CP5_TEST_CMAKE_REDACT}")
endif()

set(ZEPHYR_EXTRA_MODULES "${CMAKE_CURRENT_SOURCE_DIR}/cp5_hook_module")
if(WIN32)
    set(_pathsep ";")
else()
    set(_pathsep ":")
endif()
set(_pythonpath "${ZEPHYR_EXTRA_MODULES}/python")
if(DEFINED ENV{PYTHONPATH})
    string(APPEND _pythonpath "${_pathsep}$ENV{PYTHONPATH}")
endif()
set(ENV{PYTHONPATH} "${_pythonpath}")
set(ENV{CP5_TEST_EXPECT_PYTHONPATH} "${_pythonpath}")
set(ENV{CP5_TEST_EXPECT_BYTECODE} "$ENV{PYTHONDONTWRITEBYTECODE}")
if(DEFINED LIZP_CP5_BASE_FUNCTIONS)
    set(ENV{KCONFIG_FUNCTIONS} "${LIZP_CP5_BASE_FUNCTIONS}")
else()
    set(ENV{KCONFIG_FUNCTIONS} "lizp_cp5_user_functions")
endif()
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lizp_kconfig_snapshot)

if(NOT "$ENV{PYTHONPATH}" STREQUAL "${_pythonpath}"
   OR NOT "$ENV{PYTHONDONTWRITEBYTECODE}" STREQUAL "$ENV{CP5_TEST_EXPECT_BYTECODE}")
    message(FATAL_ERROR "Lizp changed the application configure environment")
endif()
get_property(_generation GLOBAL PROPERTY _BVM_LIZP_KCONFIG_GENERATION)
set(_stage "${APPLICATION_BINARY_DIR}/.lizp-cp5-${_generation}")
if(DEFINED ENV{LIZP_CP5_TEST_OTHER_IMAGE})
    file(SHA256 "${_stage}/snapshot.json" _cp5_stage_before)
    set(_cp5_other_dir "${CMAKE_BINARY_DIR}/cp5-other-image")
    file(MAKE_DIRECTORY "${_cp5_other_dir}")
    file(WRITE "${_cp5_other_dir}/Kconfig"
        "mainmenu \"other image\"\nconfig LIZP_STATIC\n    bool\n    default y\nconfig OTHER_ONLY\n    bool\n    default y\n")
    file(WRITE "${_cp5_other_dir}/empty.conf" "")
    _bvm_lizp_kconfig_begin_environment()
    execute_process(
        COMMAND "${CMAKE_COMMAND}" -E env
            ${COMMON_KCONFIG_ENV_SETTINGS}
            "KCONFIG_CONFIG=${_cp5_other_dir}/.config"
            "BOARD=cp5_other_image"
            "${PYTHON_EXECUTABLE}" -B "${ZEPHYR_BASE}/scripts/kconfig/kconfig.py"
            "--zephyr-base=${ZEPHYR_BASE}"
            "${_cp5_other_dir}/Kconfig"
            "${_cp5_other_dir}/.config"
            "${_cp5_other_dir}/autoconf.h"
            "${_cp5_other_dir}/sources.txt"
            "${_cp5_other_dir}/empty.conf"
        WORKING_DIRECTORY "${_cp5_other_dir}"
        RESULT_VARIABLE _cp5_other_result
        OUTPUT_QUIET
        ERROR_VARIABLE _cp5_other_error
    )
    _bvm_lizp_kconfig_end_environment()
    if("${_cp5_other_result}" STREQUAL "0")
        message(FATAL_ERROR "other-image Kconfig frontend unexpectedly succeeded")
    endif()
    if(NOT "${_cp5_other_error}" MATCHES
       "Kconfig frontend does not belong to the prepared image")
        message(FATAL_ERROR "other-image frontend did not fail at the prepared-image guard")
    endif()
    file(SHA256 "${_stage}/snapshot.json" _cp5_stage_after)
    if(NOT "${_cp5_stage_before}" STREQUAL "${_cp5_stage_after}")
        message(FATAL_ERROR "other-image Kconfig frontend changed the prepared snapshot")
    endif()
endif()
if(DEFINED ENV{LIZP_CP5_TEST_TAMPER_OUTPUT})
    file(APPEND "${_stage}/snapshot.json" " ")
endif()
if(DEFINED ENV{LIZP_CP5_TEST_LATE_CHECKSUM_ALIAS})
    # At this point Zephyr has completed its writes. Exercise the finalizer's
    # second alias check independently of the live-model hook.
    file(RENAME "${merge_config_files_checksum_file}" "${merge_config_files_checksum_file}.saved")
    file(CREATE_LINK
        "${APPLICATION_BINARY_DIR}/lizp-static/lizp_kconfig.json"
        "${merge_config_files_checksum_file}"
        SYMBOLIC)
endif()
target_sources(app PRIVATE src/main.c)
