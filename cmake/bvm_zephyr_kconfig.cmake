# CP5 hooks for a Zephyr module's early modules.cmake and post-Kconfig glue.
include_guard(GLOBAL)

function(bvm_zephyr_kconfig_prepare_snapshot)
    get_filename_component(_build "${APPLICATION_BINARY_DIR}" REALPATH)
    get_filename_component(_project_binary "${PROJECT_BINARY_DIR}" REALPATH)
    string(RANDOM LENGTH 32 ALPHABET "0123456789abcdef" _generation)
    set_property(GLOBAL PROPERTY _BVM_LIZP_KCONFIG_BUILD "${_build}")
    set_property(GLOBAL PROPERTY _BVM_LIZP_KCONFIG_CONFIG "${_project_binary}/.config")
    set_property(GLOBAL PROPERTY _BVM_LIZP_KCONFIG_GENERATION "${_generation}")

    # CMake interprets standalone names such as PARENT_SCOPE and CACHE even
    # in quoted arguments to set(). Encode before storing the raw key list.
    if(DEFINED LIZP_KCONFIG_REDACT)
        string(HEX "${LIZP_KCONFIG_REDACT}" _redact)
    else()
        string(HEX "$ENV{LIZP_KCONFIG_REDACT}" _redact)
    endif()
    set_property(GLOBAL PROPERTY _BVM_LIZP_KCONFIG_REDACT "${_redact}")

    # Zephyr loads kconfig.cmake by module name. Scope the bridge to this
    # include, rather than embedding its environment in every Kconfig target.
    list(FIND CMAKE_MODULE_PATH "${ZEPHYR_BASE}/cmake/modules" _zephyr_modules)
    if(NOT _zephyr_modules EQUAL -1)
        list(INSERT CMAKE_MODULE_PATH ${_zephyr_modules}
            "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/bvm_zephyr_modules")
        set(CMAKE_MODULE_PATH "${CMAKE_MODULE_PATH}" PARENT_SCOPE)
    endif()
endfunction()

function(_bvm_lizp_kconfig_begin_environment)
    get_filename_component(_tools "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../tools" REALPATH)
    if(WIN32)
        set(_separator ";")
    else()
        set(_separator ":")
    endif()
    set(_pythonpath "${_tools}")
    if(DEFINED ENV{PYTHONPATH} AND NOT "$ENV{PYTHONPATH}" STREQUAL "")
        set(_pythonpath "$ENV{PYTHONPATH}${_separator}${_tools}")
    endif()

    # Save the environment to restore when the include returns. Also give
    # Python the original startup settings so Kconfig sees its usual inputs.
    set(_python_env PYTHONPATH KCONFIG_FUNCTIONS PYTHONDONTWRITEBYTECODE)
    set(_request BUILD CONFIG GENERATION REDACT)
    set(_names ${_python_env})
    foreach(_name IN LISTS _python_env)
        list(APPEND _names "LIZP_CP5_ORIGINAL_${_name}")
    endforeach()
    foreach(_name IN LISTS _request)
        list(APPEND _names "LIZP_CP5_${_name}")
    endforeach()
    foreach(_name IN LISTS _names)
        if(DEFINED ENV{${_name}})
            set(_bvm_cp5_saved_${_name} "x$ENV{${_name}}")
        else()
            unset(_bvm_cp5_saved_${_name})
        endif()
        set(_bvm_cp5_saved_${_name} "${_bvm_cp5_saved_${_name}}" PARENT_SCOPE)
    endforeach()
    set(_bvm_cp5_env_names "${_names}" PARENT_SCOPE)
    foreach(_name IN LISTS _python_env)
        set(ENV{LIZP_CP5_ORIGINAL_${_name}} "${_bvm_cp5_saved_${_name}}")
    endforeach()
    foreach(_name IN LISTS _request)
        get_property(_value GLOBAL PROPERTY "_BVM_LIZP_KCONFIG_${_name}")
        set(ENV{LIZP_CP5_${_name}} "${_value}")
    endforeach()
    set(ENV{KCONFIG_FUNCTIONS} "lizp_zephyr_kconfig_functions")
    set(ENV{PYTHONPATH} "${_pythonpath}")
    set(ENV{PYTHONDONTWRITEBYTECODE} "1")
endfunction()

function(_bvm_lizp_kconfig_end_environment)
    foreach(_name IN LISTS _bvm_cp5_env_names)
        if(NOT "${_bvm_cp5_saved_${_name}}" STREQUAL "")
            string(SUBSTRING "${_bvm_cp5_saved_${_name}}" 1 -1 _value)
            set(ENV{${_name}} "${_value}")
        else()
            unset(ENV{${_name}})
        endif()
        unset(_bvm_cp5_saved_${_name} PARENT_SCOPE)
    endforeach()
    unset(_bvm_cp5_env_names PARENT_SCOPE)
endfunction()

function(bvm_zephyr_kconfig_verify_snapshot)
    if(NOT CONFIG_LIZP_STATIC)
        return()
    endif()
    get_property(_generation GLOBAL PROPERTY _BVM_LIZP_KCONFIG_GENERATION)
    if(NOT _generation)
        message(FATAL_ERROR "Lizp's pre-Kconfig module hook did not prepare this image")
    endif()
    set(_tools "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../tools")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${_tools}/lizp_zephyr_kconfig.py"
        "${_tools}/lizp_zephyr_kconfig_functions.py")
    get_filename_component(_build "${APPLICATION_BINARY_DIR}" REALPATH)
    set(_board "${BOARD}")
    if(DEFINED BOARD_REVISION AND NOT "${BOARD_REVISION}" STREQUAL "")
        string(APPEND _board "@${BOARD_REVISION}")
    endif()
    if(DEFINED BOARD_QUALIFIERS AND NOT "${BOARD_QUALIFIERS}" STREQUAL "")
        string(APPEND _board "/${BOARD_QUALIFIERS}")
    endif()

    # Cached kconfig.py receives .config instead of the full fragment list.
    # Recheck all fragment paths, including logical aliases, before publishing.
    # CP6 must also preflight its Lizp inputs and outputs.
    set(_protect_args "")
    foreach(_path IN LISTS merge_config_files input_configs parsed_kconfig_sources_list)
        if(NOT "${_path}" STREQUAL "")
            list(APPEND _protect_args "--protect" "${_path}")
        endif()
    endforeach()
    foreach(_path IN ITEMS "${DOTCONFIG}" "${DOTCONFIG}.old"
            "${DOTCONFIG}-trace.json" "${DOTCONFIG}-trace.pickle" "${AUTOCONF_H}"
            "${PARSED_KCONFIG_SOURCES_TXT}" "${KCONFIG_ROOT}"
            "${merge_config_files_checksum_file}")
        if(NOT "${_path}" STREQUAL "")
            list(APPEND _protect_args "--protect" "${_path}")
        endif()
    endforeach()
    execute_process(
        COMMAND "${PYTHON_EXECUTABLE}" -B "${_tools}/lizp_zephyr_kconfig.py"
            --build "${_build}" --generation "${_generation}" --board "${_board}"
            ${_protect_args}
        RESULT_VARIABLE _result
        WORKING_DIRECTORY "${APPLICATION_SOURCE_DIR}")
    if(NOT "${_result}" STREQUAL "0")
        message(FATAL_ERROR "Lizp Kconfig snapshot finalization failed")
    endif()
endfunction()
