set(indexed_source "${CMAKE_CURRENT_SOURCE_DIR}")
foreach(mode IN ITEMS fixed planned)
    set(generated "${CMAKE_CURRENT_BINARY_DIR}/${mode}")
    set(machine_c "${generated}/bvm_machine_indexed_sample.c")
    set(machine_h "${generated}/bvm_machine_indexed_sample.h")
    set(access "${generated}/lz_vms.h")
    set(contract "${generated}/machine-contract.lizp")
    set_property(DIRECTORY PROPERTY indexed_${mode}_contract "${contract}")
    set(declaration "${indexed_source}/machine.lizp")
    set(plan_args)
    set(layouts 0 1)
    if(mode STREQUAL "planned")
        set(declaration "${indexed_source}/planned.lizp")
        set(plan_args --known-behavior-source "${indexed_source}/replacement.lizp")
        set(layouts 0)
    endif()
    add_custom_command(
        OUTPUT "${machine_c}" "${machine_h}" "${access}" "${contract}" "${generated}/vm_resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${declaration}" --emit vm --declarations board_api.h --trait "${indexed_source}/trait.lizp"
                --behavior-source "${indexed_source}/initial.lizp" --export-machine-contract
                --out-dir "${generated}" ${plan_args}
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${declaration}" --emit vm-access --out-dir "${generated}"
        DEPENDS "${declaration}" "${indexed_source}/trait.lizp" "${indexed_source}/initial.lizp"
                "${indexed_source}/replacement.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_custom_target(bvm_indexed_codegen_${mode} DEPENDS "${machine_c}" "${machine_h}" "${access}" "${contract}")
    foreach(layout IN LISTS layouts)
        set(target bvm_indexed_${mode}_${layout})
        add_executable(${target} main.c "${machine_c}")
        add_dependencies(${target} bvm_indexed_codegen_${mode})
        target_include_directories(${target} PRIVATE "${PROJECT_SOURCE_DIR}/libraries/std"
                                   "${indexed_source}" "${generated}")
        target_compile_definitions(${target} PRIVATE BOARD_LAYOUT_B=${layout} PLANNED=$<STREQUAL:${mode},planned>)
        target_link_libraries(${target} PRIVATE bvm)
        target_compile_options(${target} PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    endforeach()
endforeach()
get_property(fixed_contract DIRECTORY PROPERTY indexed_fixed_contract)
get_property(planned_contract DIRECTORY PROPERTY indexed_planned_contract)
add_executable(bvm_indexed_witness "${PROJECT_SOURCE_DIR}/tests/indexed_location_witnesses.c")
target_include_directories(bvm_indexed_witness PRIVATE "${indexed_source}")
target_compile_definitions(bvm_indexed_witness PRIVATE BOARD_LAYOUT_B=0)
target_compile_options(bvm_indexed_witness PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
target_link_libraries(bvm_indexed_witness PRIVATE bvm)
add_test(NAME indexed_locations_replacement COMMAND "${Python3_EXECUTABLE}" -B -m
         samples.host.indexed_locations.run "${CMAKE_CURRENT_BINARY_DIR}/replay"
         --fixed "$<TARGET_FILE:bvm_indexed_fixed_0>" "$<TARGET_FILE:bvm_indexed_fixed_1>" "${fixed_contract}"
         --planned "$<TARGET_FILE:bvm_indexed_planned_0>" "${planned_contract}"
         --witness "$<TARGET_FILE:bvm_indexed_witness>")
add_test(NAME lizp_indexed_locations COMMAND "${Python3_EXECUTABLE}" -B -m unittest
         frontends.lizp.tests.test_indexed_locations)
set_tests_properties(indexed_locations_replacement lizp_indexed_locations
                     PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
