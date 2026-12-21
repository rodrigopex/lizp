# Run lizpc as a build step and record the invocation for editor tooling.
#
#   bvm_lizpc(OUTPUT <file>... ARGS <lizpc argument>... INPUTS <.lizp file>...
#             [BYPRODUCTS <file>...] [DEPENDS <file>...] [WORKING_DIRECTORY <dir>])
#
# ARGS are exactly what lizpc receives. INPUTS are every .lizp file the
# invocation reads (the source plus any --trait, --behavior-source and
# --vm-source); relative INPUTS resolve against the current source directory.
# Each call is also written to ${CMAKE_BINARY_DIR}/lizp_commands.json at the end
# of configuration; see spec/lizp-commands-v1.md.
include_guard(GLOBAL)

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
    list(JOIN entries ",\n    " joined)
    set(content "{\n  \"version\": 1,\n  \"commands\": [\n    ${joined}\n  ]")
    get_property(compositions GLOBAL PROPERTY _BVM_LIZP_STATIC_COMPOSITIONS)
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
    set(path "${CMAKE_BINARY_DIR}/lizp_commands.json")
    set(previous "")
    if(EXISTS "${path}")
        file(READ "${path}" previous)
    endif()
    if(NOT previous STREQUAL content)
        file(WRITE "${path}" "${content}")
    endif()
endfunction()

function(_bvm_lizpc_schedule_commands)
    get_property(deferred GLOBAL PROPERTY _BVM_LIZPC_DEFERRED)
    if(NOT deferred)
        set_property(GLOBAL PROPERTY _BVM_LIZPC_DEFERRED TRUE)
        cmake_language(DEFER DIRECTORY "${CMAKE_SOURCE_DIR}" CALL _bvm_lizpc_write_commands)
    endif()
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

    get_filename_component(BVM_ROOT "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/.." ABSOLUTE)
    include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
    set(byproducts "")
    if(arg_BYPRODUCTS)
        set(byproducts BYPRODUCTS ${arg_BYPRODUCTS})
    endif()
    add_custom_command(
        OUTPUT ${arg_OUTPUT}
        ${byproducts}
        COMMAND "${Python3_EXECUTABLE}" -B "${BVM_ROOT}/tools/lizpc" ${arg_ARGS}
        DEPENDS ${inputs} ${arg_DEPENDS} ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${directory}"
        VERBATIM)

    _bvm_lizpc_json_string(json_directory "${directory}")
    _bvm_lizpc_json_array(json_arguments ${arg_ARGS})
    _bvm_lizpc_json_array(json_inputs ${inputs})
    set_property(GLOBAL APPEND PROPERTY _BVM_LIZPC_COMMANDS
        "{\"directory\": ${json_directory}, \"arguments\": ${json_arguments}, \"inputs\": ${json_inputs}}")
    _bvm_lizpc_schedule_commands()
endfunction()
