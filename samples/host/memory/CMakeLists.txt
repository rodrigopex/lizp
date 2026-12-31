set(generated "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(compiler "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc")
set(sources)
foreach(name automatic bounded sealed vacant)
    set(preload)
    set(planning)
    if(NOT name STREQUAL "vacant")
        set(preload --behavior-source "${CMAKE_CURRENT_SOURCE_DIR}/known.lizp")
    endif()
    if(name STREQUAL "automatic")
        set(planning --known-behavior-source "${CMAKE_CURRENT_SOURCE_DIR}/known.lizp"
                     --export-machine-contract)
    elseif(name STREQUAL "sealed")
        set(planning --plan-memory)
    endif()
    set(dest "${generated}/${name}")
    set(c "${dest}/bvm_machine_${name}.c")
    set(h "${dest}/bvm_machine_${name}.h")
    add_custom_command(OUTPUT "${c}" "${h}"
        COMMAND ${compiler} "${CMAKE_CURRENT_SOURCE_DIR}/${name}.lizp" --emit vm
                --declarations board_api.h --trait "${CMAKE_CURRENT_SOURCE_DIR}/trait.lizp"
                ${preload} ${planning} --out-dir "${dest}"
        DEPENDS "${name}.lizp" trait.lizp known.lizp ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    list(APPEND sources "${c}" "${h}")
endforeach()
set(access "${generated}/lz_vms.h")
add_custom_command(OUTPUT "${access}"
    COMMAND ${compiler} "${CMAKE_CURRENT_SOURCE_DIR}/automatic.lizp" --emit vm-access
            --vm-source "${CMAKE_CURRENT_SOURCE_DIR}/bounded.lizp"
            --vm-source "${CMAKE_CURRENT_SOURCE_DIR}/sealed.lizp"
            --vm-source "${CMAKE_CURRENT_SOURCE_DIR}/vacant.lizp" --out-dir "${generated}"
    DEPENDS automatic.lizp bounded.lizp sealed.lizp vacant.lizp ${BVM_LIZPC_DEPENDS}
    VERBATIM)
foreach(name twice dense deep huge)
    set(source updates.lizp)
    if(name STREQUAL "twice")
        set(source known.lizp)
    endif()
    set(inc "${generated}/${name}/package.inc")
    add_custom_command(OUTPUT "${inc}"
        COMMAND ${compiler} "${CMAKE_CURRENT_SOURCE_DIR}/${source}" --emit package
                --behavior "${name}" --trait "${CMAKE_CURRENT_SOURCE_DIR}/trait.lizp"
                --out-dir "${generated}/${name}"
        DEPENDS "${source}" trait.lizp ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    list(APPEND sources "${inc}")
endforeach()
add_executable(bvm_memory_sample main.c "${access}" ${sources})
target_include_directories(bvm_memory_sample PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}" "${generated}"
    "${generated}/automatic" "${generated}/bounded" "${generated}/sealed" "${generated}/vacant")
target_link_libraries(bvm_memory_sample PRIVATE bvm)
target_compile_options(bvm_memory_sample PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
add_test(NAME planned_memory_replacement COMMAND bvm_memory_sample)
