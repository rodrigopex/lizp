# Run lizpc as a build step and record the invocation for editor tooling.
#
#   bvm_lizpc(OUTPUT <file>... ARGS <lizpc argument>... INPUTS <.lizp file>...
#             [BYPRODUCTS <file>...] [DEPENDS <file>...] [WORKING_DIRECTORY <dir>])
#
# ARGS are exactly what lizpc receives. INPUTS are every .lizp file the
# invocation reads (the source plus any --trait, --machine-contract,
# --behavior-source, --known-behavior-source and --vm-source); relative INPUTS resolve against the
# current source directory.
# Each call is also written to ${CMAKE_BINARY_DIR}/lizp_commands.json at the end
# of configuration; see spec/lizp-commands-v1.md.
include_guard(GLOBAL)

# Keep unset properties from exposing similarly named application cache values.
set_property(GLOBAL PROPERTY _BVM_LIZPC_COMMANDS "")
set_property(GLOBAL PROPERTY _BVM_LIZPC_PROTECTED_PATHS "")
set_property(GLOBAL PROPERTY _BVM_LIZPC_WITHDRAWN "")
set_property(GLOBAL PROPERTY _BVM_LIZPC_DEFERRED FALSE)
set_property(GLOBAL PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS "")

# JSON string literal for VALUE. Paths and arguments contain no control characters.
function(_bvm_lizpc_json_string out value)
    string(REPLACE "\\" "\\\\" value "${value}")
    string(REPLACE "\"" "\\\"" value "${value}")
    set(${out} "\"${value}\"" PARENT_SCOPE)
endfunction()

function(_bvm_lizpc_json_array out)
    set(items "")
    foreach(value IN LISTS ARGN)
        _bvm_lizpc_json_string(item "${value}")
        list(APPEND items "${item}")
    endforeach()
    list(JOIN items ", " joined)
    set(${out} "[${joined}]" PARENT_SCOPE)
endfunction()

function(_bvm_lizpc_write_commands)
    get_property(entries GLOBAL PROPERTY _BVM_LIZPC_COMMANDS)
    get_property(compositions GLOBAL PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS)
    get_property(withdrawn GLOBAL PROPERTY _BVM_LIZPC_WITHDRAWN)
    set(path "${CMAKE_BINARY_DIR}/lizp_commands.json")
    if(withdrawn AND NOT entries AND NOT compositions)
        # A disabled Zephyr image with no explicit requests has no database.
        return()
    endif()
    if(withdrawn)
        # Treat a removed database like any other missing configure output.
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${path}")
    endif()
    list(JOIN entries ",\n    " joined)
    set(content "{\n  \"version\": 1,\n  \"commands\": [\n    ${joined}\n  ]")
    if(compositions)
        list(JOIN compositions ",\n    " joined)
        string(APPEND content ",\n  \"static_compositions\": [\n    ${joined}\n  ]")
    endif()
    string(APPEND content "\n}\n")
    # Validate before writing so a malformed entry fails configuration.
    string(JSON version ERROR_VARIABLE error GET "${content}" version)
    if(error)
        message(FATAL_ERROR "bvm_lizpc: invalid lizp_commands.json: ${error}")
    endif()
    # Rewrite only on change so tools watching the file see real updates.
    set(previous "")
    if(withdrawn AND EXISTS "${withdrawn}")
        file(READ "${withdrawn}" previous)
        if(previous STREQUAL content)
            # Rename preserves mtime: cached Zephyr configure with equal
            # inputs must not invalidate any static build rules.
            file(RENAME "${withdrawn}" "${path}")
            return()
        endif()
        set(previous "")
    endif()
    if(EXISTS "${path}")
        file(READ "${path}" previous)
    endif()
    if(NOT previous STREQUAL content)
        file(WRITE "${path}" "${content}")
    endif()
endfunction()

function(_bvm_lizpc_withdraw_commands)
    # The app may have included the standalone helper before find_package.
    cmake_language(DEFER DIRECTORY "${CMAKE_SOURCE_DIR}" CANCEL_CALL bvm_lizpc_write_commands)
    set(path "${CMAKE_BINARY_DIR}/lizp_commands.json")
    set(withdrawn "${CMAKE_BINARY_DIR}/CMakeFiles/lizp_commands.previous.json")
    if(IS_SYMLINK "${path}" OR IS_SYMLINK "${withdrawn}" OR
       IS_DIRECTORY "${path}" OR IS_DIRECTORY "${withdrawn}")
        message(FATAL_ERROR "Lizp image database paths must be regular files in the private build directory")
    endif()
    if(EXISTS "${path}")
        file(RENAME "${path}" "${withdrawn}")
    endif()
    set_property(GLOBAL PROPERTY _BVM_LIZPC_WITHDRAWN "${withdrawn}")
    set_property(GLOBAL PROPERTY _BVM_LIZPC_DEFERRED TRUE)
endfunction()

function(_bvm_lizpc_schedule_commands)
    get_property(deferred GLOBAL PROPERTY _BVM_LIZPC_DEFERRED)
    if(NOT deferred)
        set_property(GLOBAL PROPERTY _BVM_LIZPC_DEFERRED TRUE)
        cmake_language(DEFER DIRECTORY "${CMAKE_SOURCE_DIR}"
            ID bvm_lizpc_write_commands CALL _bvm_lizpc_write_commands)
    endif()
endfunction()

# Reserve known paths for the Zephyr automatic composition preflight.
function(_bvm_lizpc_protect_paths base)
    foreach(path IN LISTS ARGN)
        if(path MATCHES "\\$<")
            continue()
        endif()
        if(NOT IS_ABSOLUTE "${path}")
            set(path "${base}/${path}")
        endif()
        set_property(GLOBAL APPEND PROPERTY _BVM_LIZPC_PROTECTED_PATHS "${path}")
    endforeach()
endfunction()

# Static rules pin the exact distributed bytes both in their invocation and
# their editor record. Read the compiler-owned manifest to keep one path list.
function(_bvm_lizpc_prelude revision_out paths_out)
    set(manifest "${BVM_ROOT}/frontends/lizp/static_prelude.py")
    execute_process(
        COMMAND "${Python3_EXECUTABLE}" -B -m frontends.lizp.static_prelude ${ARGN}
        WORKING_DIRECTORY "${BVM_ROOT}"
        RESULT_VARIABLE status OUTPUT_VARIABLE metadata ERROR_VARIABLE error)
    if(NOT status STREQUAL "0")
        message(FATAL_ERROR "bvm_lizpc: cannot identify static prelude (${status}): ${error}")
    endif()
    string(JSON revision GET "${metadata}" revision)
    string(JSON count LENGTH "${metadata}" paths)
    math(EXPR last "${count} - 1")
    set(paths "")
    foreach(index RANGE 0 ${last})
        string(JSON path GET "${metadata}" paths ${index})
        list(APPEND paths "${path}")
    endforeach()
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${manifest}" ${paths})
    set(${revision_out} "${revision}" PARENT_SCOPE)
    set(${paths_out} "${paths}" PARENT_SCOPE)
endfunction()

function(bvm_lizpc)
    cmake_parse_arguments(PARSE_ARGV 0 arg "" "WORKING_DIRECTORY"
                          "OUTPUT;BYPRODUCTS;ARGS;INPUTS;DEPENDS")
    if(arg_UNPARSED_ARGUMENTS OR NOT arg_OUTPUT OR NOT arg_ARGS OR NOT arg_INPUTS)
        message(FATAL_ERROR "bvm_lizpc requires OUTPUT, ARGS and INPUTS")
    endif()
    if(NOT Python3_EXECUTABLE)
        find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    endif()
    set(directory "${arg_WORKING_DIRECTORY}")
    if(directory STREQUAL "")
        # add_custom_command's default working directory.
        set(directory "${CMAKE_CURRENT_BINARY_DIR}")
    endif()
    set(inputs "")
    foreach(input IN LISTS arg_INPUTS)
        get_filename_component(input "${input}" ABSOLUTE BASE_DIR "${CMAKE_CURRENT_SOURCE_DIR}")
        list(APPEND inputs "${input}")
    endforeach()
    list(REMOVE_DUPLICATES inputs)
    _bvm_lizpc_protect_paths("${CMAKE_CURRENT_SOURCE_DIR}" ${arg_INPUTS})
    _bvm_lizpc_protect_paths("${CMAKE_CURRENT_BINARY_DIR}" ${arg_OUTPUT} ${arg_BYPRODUCTS})
    # Relative file dependencies can refer to the source or build directory.
    foreach(dependency IN LISTS arg_DEPENDS)
        if(NOT TARGET "${dependency}")
            _bvm_lizpc_protect_paths("${CMAKE_CURRENT_BINARY_DIR}" "${dependency}")
            if(NOT IS_ABSOLUTE "${dependency}")
                _bvm_lizpc_protect_paths("${CMAKE_CURRENT_SOURCE_DIR}" "${dependency}")
            endif()
        endif()
    endforeach()

    get_filename_component(BVM_ROOT "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
    set(prelude_paths "")
    # Add compiler-owned static flags within the option prefix, not after
    # an end-of-options separator preceding the application's source.
    list(FIND arg_ARGS "--" options_end)
    if(options_end EQUAL -1)
        list(LENGTH arg_ARGS options_end)
    endif()
    list(SUBLIST arg_ARGS 0 ${options_end} options)
    set(emit "")
    set(emit_value FALSE)
    foreach(option IN LISTS options)
        if(emit_value)
            set(emit "${option}")
            set(emit_value FALSE)
        elseif(option STREQUAL "--emit")
            set(emit_value TRUE)
        elseif(option MATCHES "^--emit=(.*)$")
            set(emit "${CMAKE_MATCH_1}")
        endif()
    endforeach()
    if(emit STREQUAL "static")
        set(static_args "")
        if("--no-prelude" IN_LIST options)
            _bvm_lizpc_prelude(prelude_revision prelude_paths --no-prelude)
        else()
            _bvm_lizpc_prelude(prelude_revision prelude_paths)
            if(NOT "${options}" MATCHES "(^|;)--prelude-revision(;|=)")
                list(APPEND static_args --prelude-revision "${prelude_revision}")
            endif()
        endif()
        if(NOT "${options}" MATCHES "(^|;)--tier(;|=)")
            list(APPEND static_args --tier builtins)
        endif()
        if(static_args)
            list(INSERT arg_ARGS ${options_end} ${static_args})
        endif()
    endif()
    set(byproducts "")
    if(arg_BYPRODUCTS)
        set(byproducts BYPRODUCTS ${arg_BYPRODUCTS})
    endif()
    add_custom_command(
        OUTPUT ${arg_OUTPUT}
        ${byproducts}
        COMMAND "${Python3_EXECUTABLE}" -B "${BVM_ROOT}/tools/lizpc" ${arg_ARGS}
        DEPENDS ${inputs} ${arg_DEPENDS} ${BVM_LIZPC_DEPENDS} ${prelude_paths}
        WORKING_DIRECTORY "${directory}"
        VERBATIM)

    _bvm_lizpc_json_string(json_directory "${directory}")
    _bvm_lizpc_json_array(json_arguments ${arg_ARGS})
    _bvm_lizpc_json_array(json_inputs ${inputs})
    set_property(GLOBAL APPEND PROPERTY _BVM_LIZPC_COMMANDS
        "{\"directory\": ${json_directory}, \"arguments\": ${json_arguments}, \"inputs\": ${json_inputs}}")
    _bvm_lizpc_schedule_commands()
endfunction()
