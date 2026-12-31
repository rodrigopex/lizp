set(source "${CMAKE_CURRENT_SOURCE_DIR}")
foreach(mode IN ITEMS fixed planned)
    set(out "${CMAKE_CURRENT_BINARY_DIR}/${mode}")
    set(machine "${out}/bvm_machine_ascii_sample.c")
    set(header "${out}/bvm_machine_ascii_sample.h")
    set(contract "${out}/machine-contract.lizp")
    set(extra)
    if(mode STREQUAL "planned")
        set(extra --known-behavior-source "${source}/replacement.lizp")
    endif()
    add_custom_command(
        OUTPUT "${machine}" "${header}" "${contract}" "${out}/lz_vms.h" "${out}/vm_resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${source}/${mode}.lizp" --emit vm --declarations board_api.h
                --trait "${source}/trait.lizp" --behavior-source "${source}/initial.lizp"
                --export-machine-contract --out-dir "${out}" ${extra}
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${source}/${mode}.lizp" --emit vm-access --out-dir "${out}"
        DEPENDS "${source}/${mode}.lizp" "${source}/trait.lizp" "${source}/initial.lizp"
                "${source}/replacement.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    set(target bvm_ascii_${mode})
    add_executable(${target} main.c "${machine}" "${header}" "${out}/lz_vms.h"
                   "${PROJECT_SOURCE_DIR}/tests/ascii_text_storage.c")
    target_include_directories(${target} PRIVATE "${source}" "${out}" "${PROJECT_SOURCE_DIR}/libraries/std")
    target_compile_definitions(${target} PRIVATE PLANNED=$<STREQUAL:${mode},planned>)
    target_compile_options(${target} PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    target_link_libraries(${target} PRIVATE bvm)
endforeach()
add_test(NAME ascii_text_replacement COMMAND "${Python3_EXECUTABLE}" -B -m samples.host.ascii_text.run
         "${CMAKE_CURRENT_BINARY_DIR}/replay"
         --fixed "$<TARGET_FILE:bvm_ascii_fixed>" "${CMAKE_CURRENT_BINARY_DIR}/fixed/machine-contract.lizp"
         --planned "$<TARGET_FILE:bvm_ascii_planned>" "${CMAKE_CURRENT_BINARY_DIR}/planned/machine-contract.lizp")
add_test(NAME lizp_ascii_text COMMAND "${Python3_EXECUTABLE}" -B -m unittest frontends.lizp.tests.test_ascii_text)
set_tests_properties(ascii_text_replacement lizp_ascii_text PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
