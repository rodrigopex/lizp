set(out "${CMAKE_CURRENT_BINARY_DIR}/machine")
set(machine "${out}/bvm_machine_monitoring.c")
set(header "${out}/bvm_machine_monitoring.h")
set(access "${out}/lz_vms.h")
set(contract "${out}/machine-contract.lizp")
set(report "${out}/vm_resources.json")
set(src "${CMAKE_CURRENT_SOURCE_DIR}")
add_custom_command(
    OUTPUT "${machine}" "${header}" "${access}" "${contract}" "${report}"
    COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
            "${src}/machine.lizp" --emit vm --declarations board_api.h
            --trait "${src}/trait.lizp" --behavior-source "${src}/factory.lizp"
            --known-behavior-source "${src}/update.lizp"
            --export-machine-contract --out-dir "${out}"
    COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
            "${src}/machine.lizp" --emit vm-access --out-dir "${out}"
    DEPENDS "${src}/machine.lizp" "${src}/trait.lizp" "${src}/factory.lizp"
            "${src}/update.lizp" ${BVM_LIZPC_DEPENDS}
    VERBATIM)
add_custom_target(bvm_monitoring_codegen DEPENDS "${machine}" "${header}" "${access}" "${contract}" "${report}")

foreach(layout IN ITEMS 0 1)
    set(target bvm_monitoring_${layout})
    add_executable(${target} main.c "${machine}")
    add_dependencies(${target} bvm_monitoring_codegen)
    target_include_directories(${target} PRIVATE "${src}" "${out}" "${PROJECT_SOURCE_DIR}/libraries/std")
    target_compile_definitions(${target} PRIVATE MONITOR_LAYOUT_B=${layout})
    target_compile_options(${target} PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    target_link_libraries(${target} PRIVATE bvm)
endforeach()

add_test(NAME monitoring_replacement COMMAND "${Python3_EXECUTABLE}" -B -m samples.host.monitoring.run
         "${CMAKE_CURRENT_BINARY_DIR}/replay" "${contract}"
         "$<TARGET_FILE:bvm_monitoring_0>" "$<TARGET_FILE:bvm_monitoring_1>")
set_tests_properties(monitoring_replacement PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
