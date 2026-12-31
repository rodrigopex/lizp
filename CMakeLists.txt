cmake_minimum_required(VERSION 3.20)
project(bvm VERSION 0.1.0 LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)

option(BVM_SANITIZERS "Enable AddressSanitizer and UndefinedBehaviorSanitizer" OFF)
if(CMAKE_C_COMPILER_ID MATCHES "^(AppleClang|Clang|GNU)$")
    add_compile_options(-Wall -Wextra -Wpedantic -Wconversion -Wsign-conversion -Werror)
    set(bvm_strict_prototype_flags
        -Wstrict-prototypes -Werror=strict-prototypes -Werror=old-style-definition)
    if(BVM_SANITIZERS)
        set(bvm_sanitizer_flags
            -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
    endif()
elseif(BVM_SANITIZERS)
    message(FATAL_ERROR "BVM_SANITIZERS requires GCC or Clang")
endif()

add_library(bvm STATIC core/bvm.c core/bvm_package.c core/bvm_package_flow.c core/bvm_sha256.c
                       core/bvm_behavior.c core/bvm_vm.c)
target_include_directories(bvm PUBLIC core)
if(BVM_SANITIZERS)
    target_compile_options(bvm PRIVATE ${bvm_sanitizer_flags})
    target_link_options(bvm INTERFACE -fsanitize=address,undefined)
endif()

include(CTest)
if(BUILD_TESTING)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    set(assembler "${PROJECT_SOURCE_DIR}/tools/bvm_asm.py")
    set(counter_source "${PROJECT_SOURCE_DIR}/tests/fixtures/counter.asm")
    set(counter_bytes "${PROJECT_BINARY_DIR}/counter.inc")
    add_custom_command(
        OUTPUT "${counter_bytes}"
        COMMAND "${Python3_EXECUTABLE}" "${assembler}" assemble
                "${counter_source}" "${counter_bytes}" --c-include
        DEPENDS "${counter_source}" "${assembler}" "${PROJECT_SOURCE_DIR}/spec/isa-v0.json"
        VERBATIM)
    add_executable(bvm_counter tests/fixtures/counter.c "${counter_bytes}")
    target_include_directories(bvm_counter PRIVATE "${PROJECT_BINARY_DIR}")
    target_link_libraries(bvm_counter PRIVATE bvm)
    add_executable(bvm_runtime_test tests/test_bvm.c)
    target_link_libraries(bvm_runtime_test PRIVATE bvm)
    add_executable(bvm_trusted_branch_test tests/test_bvm_trusted_branch.c core/bvm.c)
    target_include_directories(bvm_trusted_branch_test PRIVATE core)
    target_compile_definitions(bvm_trusted_branch_test PRIVATE BVM_TRUSTED_EMBEDDED)
    if(BVM_SANITIZERS)
        target_compile_options(bvm_trusted_branch_test PRIVATE ${bvm_sanitizer_flags})
        target_link_options(bvm_trusted_branch_test PRIVATE -fsanitize=address,undefined)
    endif()
    add_test(NAME trusted_core_raw_branch COMMAND bvm_trusted_branch_test)
    add_executable(bvm_package_test tests/test_bvm_package.c)
    target_link_libraries(bvm_package_test PRIVATE bvm)
    set(vm_fixture_generator "${PROJECT_SOURCE_DIR}/tests/make_vm_fixtures.py")
    set(vm_fixtures "${PROJECT_BINARY_DIR}/vm_fixtures.inc")
    add_custom_command(OUTPUT "${vm_fixtures}"
        COMMAND "${Python3_EXECUTABLE}" -B "${vm_fixture_generator}" "${vm_fixtures}"
        DEPENDS "${vm_fixture_generator}" VERBATIM)
    add_executable(bvm_vm_test tests/test_bvm_vm.c "${vm_fixtures}")
    target_include_directories(bvm_vm_test PRIVATE "${PROJECT_BINARY_DIR}")
    target_link_libraries(bvm_vm_test PRIVATE bvm)
    add_test(NAME vm_activation COMMAND bvm_vm_test)
    add_executable(bvm_msleep_test tests/test_bvm_msleep.c)
    target_link_libraries(bvm_msleep_test PRIVATE bvm)
    target_compile_options(bvm_msleep_test PRIVATE
        ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME msleep_admission COMMAND bvm_msleep_test)
    set(msleep_generated "${PROJECT_BINARY_DIR}/msleep-cli")
    set(BVM_ROOT "${PROJECT_SOURCE_DIR}")
    include(cmake/bvm_lizpc_depends.cmake)
    # generated: preloaded; empty: no preload; admission: corrupted preload;
    # wide: preloaded with L=INT32_MAX, B=UINT32_MAX and its own package.
    set(msleep_variants generated empty admission wide)
    set(msleep_outputs
        "${msleep_generated}/package/package.bvmp"
        "${msleep_generated}/wide/package/package.bvmp"
        "${msleep_generated}/admission/qualified_main.c")
    foreach(variant IN LISTS msleep_variants)
        list(APPEND msleep_outputs
            "${msleep_generated}/${variant}/bvm_machine_sleeper.c"
            "${msleep_generated}/${variant}/bvm_machine_sleeper.h")
    endforeach()
    add_custom_command(
        OUTPUT ${msleep_outputs}
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_msleep_cli.py"
                "${msleep_generated}"
        DEPENDS tests/test_msleep_cli.py ${BVM_LIZPC_DEPENDS}
                samples/zephyr/msleep/policy.lizp samples/zephyr/msleep/sleepy.lizp
                samples/zephyr/msleep/machine.lizp samples/zephyr/msleep/main.c
        VERBATIM)
    add_custom_target(bvm_msleep_artifacts DEPENDS ${msleep_outputs})
    # The parity test writes its own tree, never the compiled fixtures above.
    add_test(NAME msleep_cli_parity COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_msleep_cli.py"
        "${PROJECT_BINARY_DIR}/msleep-cli-parity")
    foreach(variant IN LISTS msleep_variants)
        set(target bvm_zephyr_msleep_${variant}_test)
        set(machine "${msleep_generated}/${variant}/bvm_machine_sleeper.c")
        set(package "${msleep_generated}/package/package.bvmp")
        if(variant STREQUAL "wide")
            set(package "${msleep_generated}/wide/package/package.bvmp")
        endif()
        add_executable(${target} tests/test_zephyr_msleep.c
            libraries/zephyr/bvm_zephyr.c "${machine}")
        # The harness includes generated C to inspect private immutable provisioning.
        set_source_files_properties("${machine}" PROPERTIES HEADER_FILE_ONLY TRUE)
        string(TOUPPER "${variant}" variant_macro)
        target_compile_definitions(${target} PRIVATE TEST_${variant_macro})
        target_include_directories(${target} PRIVATE
            "${msleep_generated}/${variant}" samples/zephyr/msleep
            tests/zephyr_stub libraries/zephyr)
        target_link_libraries(${target} PRIVATE bvm)
        add_dependencies(${target} bvm_msleep_artifacts)
        target_compile_options(${target} PRIVATE
            ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
        add_test(NAME msleep_${variant}_stub COMMAND ${target} "${package}")
        if(BVM_SANITIZERS)
            set_tests_properties(msleep_${variant}_stub PROPERTIES
                ENVIRONMENT "ASAN_OPTIONS=detect_stack_use_after_return=1")
        endif()
    endforeach()
    # fail_closed: the shipped sample. qualified_admission: a build-tree copy
    # whose qualify returns true, linked to the corrupted preload.
    foreach(sample_variant fail_closed qualified_admission)
        set(target bvm_zephyr_msleep_sample_${sample_variant}_test)
        set(machine_dir "${msleep_generated}/generated")
        if(sample_variant STREQUAL "qualified_admission")
            set(machine_dir "${msleep_generated}/admission")
        endif()
        add_executable(${target} tests/test_zephyr_sample.c libraries/zephyr/bvm_zephyr.c)
        string(TOUPPER "${sample_variant}" variant_macro)
        target_compile_definitions(${target} PRIVATE TEST_SAMPLE_${variant_macro})
        target_link_libraries(${target} PRIVATE bvm)
        add_dependencies(${target} bvm_msleep_artifacts)
        target_include_directories(${target} PRIVATE
            "${machine_dir}" samples/zephyr/msleep tests/zephyr_stub libraries/zephyr)
        target_compile_options(${target} PRIVATE
            ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
        add_test(NAME msleep_sample_${sample_variant} COMMAND ${target})
    endforeach()
    add_executable(bvm_admission_adapter tests/admission_adapter.c)
    target_link_libraries(bvm_admission_adapter PRIVATE bvm)
    add_executable(bvm_lizp_runner tests/lizp_runtime/runner.c)
    target_link_libraries(bvm_lizp_runner PRIVATE bvm)

    set(setup_dir "${PROJECT_SOURCE_DIR}/tests/fixtures/native_setup")
    set(setup_generated "${PROJECT_BINARY_DIR}/generated/native-setup")
    set(setup_outputs
        "${setup_generated}/package.bvmp"
        "${setup_generated}/package.inc"
        "${setup_generated}/resources.json"
        "${setup_generated}/bvm_manifest.h"
        "${setup_generated}/bvm_manifest.c")
    add_custom_command(
        OUTPUT ${setup_outputs}
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${setup_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${setup_dir}/setup.lizp" --emit package
                --declarations "sampling.h"
                --out-dir "${setup_generated}"
        DEPENDS
            "${setup_dir}/setup.lizp"
            "${setup_dir}/sampling.h" "${PROJECT_SOURCE_DIR}/core/bvm.h"
            "${PROJECT_SOURCE_DIR}/core/bvm_package.h" ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}"
        VERBATIM)
    add_custom_target(bvm_setup_artifacts DEPENDS ${setup_outputs})
    set(adapter_fixture "${PROJECT_SOURCE_DIR}/tests/fixtures/native_adapter")
    set(adapter_generated "${PROJECT_BINARY_DIR}/generated/native-adapter")
    set(adapter_outputs
        "${adapter_generated}/package.bvmp"
        "${adapter_generated}/package.inc"
        "${adapter_generated}/resources.json"
        "${adapter_generated}/bvm_manifest.h"
        "${adapter_generated}/bvm_manifest.c")
    add_custom_command(
        OUTPUT ${adapter_outputs}
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${adapter_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${adapter_fixture}/adapter.lizp" --emit package
                --declarations "api.h"
                --out-dir "${adapter_generated}"
        DEPENDS
            "${adapter_fixture}/adapter.lizp"
            "${adapter_fixture}/api.h" "${PROJECT_SOURCE_DIR}/core/bvm.h"
            "${PROJECT_SOURCE_DIR}/core/bvm_package.h" ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}"
        VERBATIM)
    add_custom_target(bvm_native_adapter_artifacts DEPENDS ${adapter_outputs})
    add_executable(bvm_native_setup_test
        "${setup_dir}/test.c"
        "${setup_dir}/sampling.c"
        "${setup_dir}/runtime.c"
        "${setup_generated}/bvm_manifest.c"
        "${setup_generated}/package.inc"
        "${setup_generated}/bvm_manifest.h")
    add_dependencies(bvm_native_setup_test bvm_setup_artifacts)
    target_include_directories(bvm_native_setup_test PRIVATE
        "${setup_dir}" "${setup_generated}" core)
    target_link_libraries(bvm_native_setup_test PRIVATE bvm)
    target_compile_options(bvm_native_setup_test PRIVATE ${bvm_strict_prototype_flags})
    add_test(NAME native_setup COMMAND bvm_native_setup_test
             "${setup_generated}/package.bvmp")
    add_executable(bvm_native_setup_conformance
        tests/native_setup_conformance.c
        "${setup_dir}/sampling.c"
        "${setup_dir}/runtime.c"
        "${setup_generated}/bvm_manifest.c"
        "${setup_generated}/package.inc"
        "${setup_generated}/bvm_manifest.h")
    add_dependencies(bvm_native_setup_conformance bvm_setup_artifacts)
    target_include_directories(bvm_native_setup_conformance PRIVATE
        "${setup_dir}" "${setup_generated}" core)
    target_link_libraries(bvm_native_setup_conformance PRIVATE bvm)
    target_compile_options(bvm_native_setup_conformance PRIVATE ${bvm_strict_prototype_flags})
    add_test(NAME native_setup_conformance
             COMMAND bvm_native_setup_conformance "${setup_generated}/package.bvmp")

    set(setup_sample "${PROJECT_SOURCE_DIR}/samples/host/setup")
    set(sample_generated "${PROJECT_BINARY_DIR}/generated/setup-sample")
    set(sample_sources "${sample_generated}/bvm_manifest.c"
        "${sample_generated}/bvm_manifest.h" "${sample_generated}/bvm_behavior_setup.h"
        "${sample_generated}/package.inc")
    add_custom_command(
        OUTPUT ${sample_sources}
        BYPRODUCTS "${sample_generated}/package.bvmp" "${sample_generated}/resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${setup_sample}/setup.lizp"
                --declarations setup_native.h --out-dir "${sample_generated}"
                --embedded-instance bvm_behavior_setup --grant 1
        DEPENDS "${setup_sample}/setup.lizp" "${setup_sample}/setup_native.h"
                ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}"
        VERBATIM)
    add_executable(bvm_setup_sample "${setup_sample}/main.c" ${sample_sources})
    target_include_directories(bvm_setup_sample PRIVATE "${setup_sample}" "${sample_generated}")
    target_link_libraries(bvm_setup_sample PRIVATE bvm)
    target_compile_options(bvm_setup_sample PRIVATE ${bvm_strict_prototype_flags})

    add_executable(bvm_native_adapter_test
        tests/fixtures/native_adapter/test.c
        tests/fixtures/native_adapter/api.c
        "${adapter_generated}/bvm_manifest.c"
        "${adapter_generated}/package.inc"
        "${adapter_generated}/bvm_manifest.h")
    add_dependencies(bvm_native_adapter_test bvm_native_adapter_artifacts)
    target_include_directories(bvm_native_adapter_test PRIVATE
        "${adapter_fixture}" "${adapter_generated}" core)
    target_link_libraries(bvm_native_adapter_test PRIVATE bvm)
    target_compile_options(bvm_native_adapter_test PRIVATE ${bvm_strict_prototype_flags})
    add_test(NAME native_adapter_generated_runtime COMMAND bvm_native_adapter_test)
    add_test(NAME native_adapter_prototype_rejections
             COMMAND "${Python3_EXECUTABLE}" -B
                     "${PROJECT_SOURCE_DIR}/tests/test_native_prototypes.py"
                     "${CMAKE_C_COMPILER}"
                     "${adapter_generated}/bvm_manifest.c"
                     "${adapter_generated}"
                     "${PROJECT_SOURCE_DIR}/core")
    set_tests_properties(native_adapter_prototype_rejections PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_native_build
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_native_build)
    add_test(NAME lizpc
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_cli)
    add_test(NAME native_setup_variants
             COMMAND "${Python3_EXECUTABLE}" -B
                     "${PROJECT_SOURCE_DIR}/tests/test_native_setup.py"
                     "$<TARGET_FILE:bvm_native_setup_conformance>"
                     "${setup_dir}/setup.lizp"
                     "${setup_generated}/resources.json"
                     "${setup_generated}/package.bvmp")
    set_tests_properties(lizp_native_build lizpc PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    set(vm_source "${PROJECT_SOURCE_DIR}/tests/fixtures/vm_generated")
    set(vm_generated "${PROJECT_BINARY_DIR}/generated/vm")
    set(vm_outputs)
    foreach(pair "machine|demo" "empty|empty" "sealed|sealed" "names|demo_init")
        string(REPLACE "|" ";" pair "${pair}")
        list(GET pair 0 source_name)
        list(GET pair 1 machine_name)
        set(outputs "${vm_generated}/${machine_name}/bvm_machine_${machine_name}.c"
                    "${vm_generated}/${machine_name}/bvm_machine_${machine_name}.h"
                    "${vm_generated}/${machine_name}/vm_resources.json")
        set(preload_args)
        if(source_name STREQUAL "sealed" OR source_name STREQUAL "names")
            set(preload_args --behavior-source "${vm_source}/replacement.lizp")
        endif()
        add_custom_command(OUTPUT ${outputs}
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                    "${vm_source}/${source_name}.lizp" --emit vm --declarations api.h
                    --trait "${vm_source}/trait.lizp" ${preload_args}
                    --out-dir "${vm_generated}/${machine_name}"
            DEPENDS "${vm_source}/${source_name}.lizp" "${vm_source}/trait.lizp"
                    "${vm_source}/replacement.lizp" ${BVM_LIZPC_DEPENDS}
            WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
        list(APPEND vm_outputs ${outputs})
    endforeach()
    add_custom_command(OUTPUT "${vm_generated}/lz_vms.h"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${vm_source}/machine.lizp" --emit vm-access
                --vm-source "${vm_source}/empty.lizp"
                --vm-source "${vm_source}/sealed.lizp"
                --vm-source "${vm_source}/names.lizp" --out-dir "${vm_generated}"
        DEPENDS "${vm_source}/machine.lizp" "${vm_source}/empty.lizp"
                "${vm_source}/sealed.lizp" "${vm_source}/names.lizp" ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
    # Each named standalone package is compiled once, never against either VM.
    foreach(behavior stateful larger)
        add_custom_command(OUTPUT "${vm_generated}/${behavior}/package.bvmp"
                                  "${vm_generated}/${behavior}/package.inc"
                                  "${vm_generated}/${behavior}/resources.json"
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                    "${vm_source}/replacement.lizp" --emit package --behavior "${behavior}"
                    --trait "${vm_source}/trait.lizp" --out-dir "${vm_generated}/${behavior}"
            DEPENDS "${vm_source}/replacement.lizp" "${vm_source}/trait.lizp"
                    ${BVM_LIZPC_DEPENDS}
            WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
    endforeach()
    add_custom_command(OUTPUT "${vm_generated}/negative.inc"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${vm_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/tests/make_generated_vm_negatives.py"
                "${vm_generated}/negative.inc"
        DEPENDS tests/make_generated_vm_negatives.py tests/make_vm_fixtures.py VERBATIM)
    add_executable(bvm_generated_vm_test "${vm_source}/test.c" ${vm_outputs}
        "${vm_generated}/stateful/package.inc" "${vm_generated}/larger/package.inc"
        "${vm_generated}/lz_vms.h" "${vm_generated}/negative.inc")
    target_include_directories(bvm_generated_vm_test PRIVATE "${vm_source}" "${vm_generated}")
    target_link_libraries(bvm_generated_vm_test PRIVATE bvm)
    target_compile_options(bvm_generated_vm_test PRIVATE
        ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME generated_vm_portability COMMAND bvm_generated_vm_test
             "${vm_generated}/stateful/package.bvmp" "${vm_generated}/larger/package.bvmp")
    add_test(NAME lizp_vm_build COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_vm_build)
    set_tests_properties(lizp_vm_build PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_trait_build COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_trait_build)
    set_tests_properties(lizp_trait_build PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    set(contract_source "${PROJECT_SOURCE_DIR}/samples/host/machine_contract")
    set(contract_generated "${PROJECT_BINARY_DIR}/generated/machine_contract")
    set(contract_machine "${contract_generated}/bvm_machine_monitor.c")
    set(contract_access "${contract_generated}/lz_vms.h")
    set(machine_contract "${contract_generated}/machine-contract.lizp")
    add_custom_command(
        OUTPUT "${contract_machine}" "${contract_generated}/bvm_machine_monitor.h"
               "${contract_generated}/vm_resources.json" "${contract_access}" "${machine_contract}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${contract_source}/machine.lizp" --emit vm --declarations board_api.h
                --trait "${contract_source}/trait.lizp"
                --behavior-source "${contract_source}/initial.lizp"
                --export-machine-contract --out-dir "${contract_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${contract_source}/machine.lizp" --emit vm-access --out-dir "${contract_generated}"
        DEPENDS "${contract_source}/machine.lizp" "${contract_source}/trait.lizp"
                "${contract_source}/initial.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_executable(bvm_machine_contract_sample "${contract_source}/main.c"
                   "${contract_machine}" "${contract_access}" "${machine_contract}")
    target_include_directories(bvm_machine_contract_sample PRIVATE
                               libraries/std "${contract_source}" "${contract_generated}")
    target_link_libraries(bvm_machine_contract_sample PRIVATE bvm)
    target_compile_options(bvm_machine_contract_sample PRIVATE
                           ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    # Replacement packages are not build inputs: the test compiles them
    # after linking, and the same executable loads both candidates.
    add_test(NAME machine_contract_replacement COMMAND "${Python3_EXECUTABLE}" -B
             "${contract_source}/run.py" "$<TARGET_FILE:bvm_machine_contract_sample>"
             "${machine_contract}" "${PROJECT_BINARY_DIR}/machine-contract-sample")
    add_test(NAME lizp_machine_contract COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_machine_contract)
    set_tests_properties(lizp_machine_contract PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    set(typed_source "${PROJECT_SOURCE_DIR}/samples/host/typed_machine")
    set(typed_generated "${PROJECT_BINARY_DIR}/generated/typed_machine")
    set(typed_c "${typed_generated}/bvm_machine_typed_monitor.c")
    set(typed_h "${typed_generated}/bvm_machine_typed_monitor.h")
    set(typed_contract "${typed_generated}/machine-contract.lizp")
    set(typed_access "${typed_generated}/lz_vms.h")
    add_custom_command(
        OUTPUT "${typed_c}" "${typed_h}" "${typed_contract}" "${typed_access}"
               "${typed_generated}/vm_resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${typed_source}/machine.lizp" --emit vm --declarations board_api.h
                --trait "${typed_source}/trait.lizp" --behavior-source "${typed_source}/initial.lizp"
                --export-machine-contract --out-dir "${typed_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${typed_source}/machine.lizp" --emit vm-access --out-dir "${typed_generated}"
        DEPENDS "${typed_source}/machine.lizp" "${typed_source}/trait.lizp"
                "${typed_source}/initial.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_executable(bvm_typed_machine_sample "${typed_source}/main.c"
                   "${typed_c}" "${typed_h}" "${typed_access}")
    target_include_directories(bvm_typed_machine_sample PRIVATE
                               libraries/std "${typed_source}" "${typed_generated}")
    target_link_libraries(bvm_typed_machine_sample PRIVATE bvm)
    target_compile_options(bvm_typed_machine_sample PRIVATE
                           ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME typed_machine_replacement COMMAND "${Python3_EXECUTABLE}" -B -m
             samples.host.typed_machine.run "$<TARGET_FILE:bvm_typed_machine_sample>"
             "${typed_contract}" "${PROJECT_BINARY_DIR}/typed-machine-sample")
    set_tests_properties(typed_machine_replacement PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_typed_machine COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_typed_machine)
    set_tests_properties(lizp_typed_machine PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    set(location_source "${PROJECT_SOURCE_DIR}/samples/host/native_locations")
    set(location_generated "${PROJECT_BINARY_DIR}/generated/native_locations")
    set(location_c "${location_generated}/bvm_machine_native_sample.c")
    set(location_h "${location_generated}/bvm_machine_native_sample.h")
    set(location_contract "${location_generated}/machine-contract.lizp")
    set(location_access "${location_generated}/lz_vms.h")
    add_custom_command(
        OUTPUT "${location_c}" "${location_h}" "${location_contract}" "${location_access}"
               "${location_generated}/vm_resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${location_source}/machine.lizp" --emit vm --declarations board_api.h
                --trait "${location_source}/trait.lizp" --behavior-source "${location_source}/initial.lizp"
                --export-machine-contract --out-dir "${location_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${location_source}/machine.lizp" --emit vm-access --out-dir "${location_generated}"
        DEPENDS "${location_source}/machine.lizp" "${location_source}/trait.lizp"
                "${location_source}/initial.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_custom_target(bvm_native_locations_codegen DEPENDS
                      "${location_c}" "${location_h}" "${location_contract}" "${location_access}")
    foreach(layout IN ITEMS 0 1)
        set(target "bvm_native_locations_${layout}")
        add_executable(${target} "${location_source}/main.c" "${location_c}")
        add_dependencies(${target} bvm_native_locations_codegen)
        target_include_directories(${target} PRIVATE libraries/std "${location_source}" "${location_generated}")
        target_compile_definitions(${target} PRIVATE BOARD_LAYOUT_B=${layout})
        target_link_libraries(${target} PRIVATE bvm)
        target_compile_options(${target} PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    endforeach()
    add_test(NAME native_locations_replacement COMMAND "${Python3_EXECUTABLE}" -B -m
             samples.host.native_locations.run "$<TARGET_FILE:bvm_native_locations_0>"
             "$<TARGET_FILE:bvm_native_locations_1>" "${location_contract}"
             "${PROJECT_BINARY_DIR}/native-locations-sample")
    set_tests_properties(native_locations_replacement PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_native_locations COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_native_locations)
    set_tests_properties(lizp_native_locations PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang")
        add_test(NAME native_location_witnesses COMMAND "${Python3_EXECUTABLE}" -B
                 "${PROJECT_SOURCE_DIR}/tests/test_location_witnesses.py" "${CMAKE_C_COMPILER}"
                 "${location_c}" "${location_generated}" "${location_source}/board_api.h"
                 "${PROJECT_SOURCE_DIR}/core" "${PROJECT_SOURCE_DIR}/libraries/std"
                 "${PROJECT_BINARY_DIR}/native-locations-sample")
    endif()

    set(lifetime_source "${PROJECT_SOURCE_DIR}/samples/host/native_lifetimes")
    set(lifetime_generated "${PROJECT_BINARY_DIR}/generated/native_lifetimes")
    set(lifetime_c "${lifetime_generated}/bvm_machine_owned_sample.c")
    set(lifetime_h "${lifetime_generated}/bvm_machine_owned_sample.h")
    set(lifetime_contract "${lifetime_generated}/machine-contract.lizp")
    set(lifetime_access "${lifetime_generated}/lz_vms.h")
    add_custom_command(
        OUTPUT "${lifetime_c}" "${lifetime_h}" "${lifetime_contract}" "${lifetime_access}"
               "${lifetime_generated}/vm_resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${lifetime_source}/machine.lizp" --emit vm --declarations board_api.h
                --trait "${lifetime_source}/trait.lizp" --behavior-source "${lifetime_source}/initial.lizp"
                --export-machine-contract --out-dir "${lifetime_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${lifetime_source}/machine.lizp" --emit vm-access --out-dir "${lifetime_generated}"
        DEPENDS "${lifetime_source}/machine.lizp" "${lifetime_source}/trait.lizp"
                "${lifetime_source}/initial.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_executable(bvm_native_lifetimes_sample "${lifetime_source}/main.c"
                   tests/native_lifetime_witnesses.c "${lifetime_c}" "${lifetime_h}" "${lifetime_access}")
    target_include_directories(bvm_native_lifetimes_sample PRIVATE libraries/std
                               "${lifetime_source}" "${lifetime_generated}")
    target_link_libraries(bvm_native_lifetimes_sample PRIVATE bvm)
    target_compile_options(bvm_native_lifetimes_sample PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    target_compile_definitions(bvm_native_lifetimes_sample PRIVATE BVM_TEST_LIFETIME_WITNESSES=1)
    add_test(NAME native_lifetimes_replacement COMMAND "${Python3_EXECUTABLE}" -B -m
             samples.host.native_lifetimes.run "$<TARGET_FILE:bvm_native_lifetimes_sample>"
             "${lifetime_contract}" "${PROJECT_BINARY_DIR}/native-lifetimes-sample")
    set_tests_properties(native_lifetimes_replacement PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_native_lifetimes COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_native_lifetimes)
    set_tests_properties(lizp_native_lifetimes PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    add_subdirectory(samples/host/indexed_locations)
    add_subdirectory(samples/host/ascii_text)
    add_subdirectory(samples/host/monitoring)
    add_subdirectory(samples/host/memory)

    # The planned v5 machine and its update use the same public contract
    # round-trip as the fixed sample, with no declared resource partitions.
    set(planned_owned "${PROJECT_BINARY_DIR}/generated/planned_owned")
    set(planned_decl "${PROJECT_SOURCE_DIR}/tests/fixtures/planned_memory/owned.lizp")
    set(planned_c "${planned_owned}/bvm_machine_planned_owned.c")
    set(planned_h "${planned_owned}/bvm_machine_planned_owned.h")
    set(planned_inc "${planned_owned}/replacement/package.inc")
    add_custom_command(OUTPUT "${planned_c}" "${planned_h}" "${planned_inc}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${planned_decl}" --emit vm --declarations board_api.h
                --trait "${lifetime_source}/trait.lizp" --behavior-source "${lifetime_source}/initial.lizp"
                --known-behavior-source "${lifetime_source}/replacement.lizp"
                --export-machine-contract --out-dir "${planned_owned}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${lifetime_source}/replacement.lizp" --emit package
                --machine-contract "${planned_owned}/machine-contract.lizp"
                --out-dir "${planned_owned}/replacement"
        DEPENDS "${planned_decl}" "${lifetime_source}/trait.lizp" "${lifetime_source}/initial.lizp"
                "${lifetime_source}/replacement.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_executable(bvm_planned_lifetimes_test tests/test_bvm_planned_lifetimes.c
                   "${planned_c}" "${planned_h}" "${planned_inc}")
    target_include_directories(bvm_planned_lifetimes_test PRIVATE libraries/std
                               "${lifetime_source}" "${planned_owned}")
    target_link_libraries(bvm_planned_lifetimes_test PRIVATE bvm)
    target_compile_options(bvm_planned_lifetimes_test PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME planned_memory_native_lifetimes COMMAND bvm_planned_lifetimes_test)
    add_test(NAME lizp_vm_memory COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_vm_memory)
    set_tests_properties(lizp_vm_memory PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    set(tick_source "${PROJECT_SOURCE_DIR}/tests/fixtures/typed_machine")
    set(tick_generated "${typed_generated}/tick")
    set(tick_c "${tick_generated}/bvm_machine_tick.c")
    set(tick_h "${tick_generated}/bvm_machine_tick.h")
    add_custom_command(OUTPUT "${tick_c}" "${tick_h}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${tick_source}/tick_vm.lizp" --emit vm --declarations board_api.h
                --trait "${tick_source}/tick_trait.lizp" --behavior-source "${tick_source}/tick_body.lizp"
                --out-dir "${tick_generated}"
        DEPENDS "${tick_source}/tick_vm.lizp" "${tick_source}/tick_trait.lizp"
                "${tick_source}/tick_body.lizp" ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    set(poll_inc "${tick_generated}/poll/package.inc")
    add_custom_command(OUTPUT "${poll_inc}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${tick_source}/poll_body.lizp" --emit package
                --trait "${tick_source}/poll_trait.lizp" --out-dir "${tick_generated}/poll"
        DEPENDS "${tick_source}/poll_trait.lizp" "${tick_source}/poll_body.lizp"
                ${BVM_LIZPC_DEPENDS}
        VERBATIM)
    add_executable(bvm_typed_tick_test tests/test_bvm_typed_tick.c "${tick_c}" "${tick_h}" "${poll_inc}")
    target_include_directories(bvm_typed_tick_test PRIVATE "${tick_generated}" "${typed_source}")
    target_link_libraries(bvm_typed_tick_test PRIVATE bvm)
    target_compile_options(bvm_typed_tick_test PRIVATE
                           ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME typed_machine_zero_frame COMMAND bvm_typed_tick_test)

    set(std_source "${PROJECT_SOURCE_DIR}/samples/host/std")
    set(std_generated "${PROJECT_BINARY_DIR}/generated/std")
    set(std_machine "${std_generated}/bvm_machine_counter.c")
    set(std_access "${std_generated}/lz_vms.h")
    set(std_package "${std_generated}/standalone/package.inc")
    add_custom_command(
        OUTPUT "${std_machine}" "${std_generated}/bvm_machine_counter.h"
               "${std_generated}/vm_resources.json" "${std_access}" "${std_package}"
               "${std_generated}/standalone/package.bvmp" "${std_generated}/standalone/resources.json"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${std_source}/machine.lizp" --emit vm --declarations bvm.h
                --trait "${std_source}/trait.lizp" --behavior-source "${std_source}/policy.lizp"
                --out-dir "${std_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${std_source}/machine.lizp" --emit vm-access --out-dir "${std_generated}"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${std_source}/policy.lizp" --emit package --trait "${std_source}/trait.lizp"
                --out-dir "${std_generated}/standalone"
        DEPENDS "${std_source}/machine.lizp" "${std_source}/trait.lizp"
                "${std_source}/policy.lizp" ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
    add_custom_target(bvm_std_artifacts DEPENDS "${std_machine}" "${std_access}" "${std_package}")
    add_executable(bvm_std_sample "${std_source}/main.c" "${std_machine}" "${std_access}")
    add_dependencies(bvm_std_sample bvm_std_artifacts)
    target_include_directories(bvm_std_sample PRIVATE libraries/std "${std_generated}")
    target_link_libraries(bvm_std_sample PRIVATE bvm)
    target_compile_options(bvm_std_sample PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_executable(bvm_std_test tests/test_bvm_std.c "${std_package}")
    add_dependencies(bvm_std_test bvm_std_artifacts)
    target_include_directories(bvm_std_test PRIVATE libraries/std "${std_generated}")
    target_link_libraries(bvm_std_test PRIVATE bvm)
    target_compile_options(bvm_std_test PRIVATE ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME std_sample COMMAND bvm_std_sample)
    add_test(NAME std_wrappers COMMAND bvm_std_test)
    add_test(NAME lizp_native_libraries COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_native_libraries)
    set_tests_properties(lizp_native_libraries PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    set(trait_vm_source "${PROJECT_SOURCE_DIR}/tests/fixtures/trait_vm")
    set(trait_vm_generated "${PROJECT_BINARY_DIR}/generated/trait_vm")
    set(trait_vm_outputs)
    foreach(pair "empty|trait_empty" "preloaded|trait_preloaded" "sealed|trait_sealed" "bad|trait_bad")
        string(REPLACE "|" ";" pair "${pair}")
        list(GET pair 0 source_name)
        list(GET pair 1 machine_name)
        set(outputs "${trait_vm_generated}/${machine_name}/bvm_machine_${machine_name}.c"
                    "${trait_vm_generated}/${machine_name}/bvm_machine_${machine_name}.h"
                    "${trait_vm_generated}/${machine_name}/vm_resources.json")
        set(preload_args)
        if(NOT source_name STREQUAL "empty")
            set(preload_args --behavior-source "${trait_vm_source}/policy.lizp")
        endif()
        add_custom_command(OUTPUT ${outputs}
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                    "${trait_vm_source}/${source_name}.lizp" --emit vm --declarations api.h
                    --trait "${trait_vm_source}/trait.lizp" ${preload_args}
                    --out-dir "${trait_vm_generated}/${machine_name}"
            DEPENDS "${trait_vm_source}/${source_name}.lizp" "${trait_vm_source}/trait.lizp"
                    "${trait_vm_source}/policy.lizp" ${BVM_LIZPC_DEPENDS}
            WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
        list(APPEND trait_vm_outputs ${outputs})
    endforeach()
    add_custom_command(OUTPUT "${trait_vm_generated}/lz_vms.h"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${trait_vm_source}/empty.lizp" --emit vm-access
                --vm-source "${trait_vm_source}/preloaded.lizp"
                --vm-source "${trait_vm_source}/sealed.lizp"
                --vm-source "${trait_vm_source}/bad.lizp"
                --out-dir "${trait_vm_generated}"
        DEPENDS "${trait_vm_source}/empty.lizp" "${trait_vm_source}/preloaded.lizp"
                "${trait_vm_source}/sealed.lizp" "${trait_vm_source}/bad.lizp"
                ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
    # Test-only corruption after host generation proves independent admission.
    add_custom_command(OUTPUT "${trait_vm_generated}/bad_corrupted.c"
        COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/tests/corrupt_vm_preload.py"
                "${trait_vm_generated}/trait_bad/bvm_machine_trait_bad.c"
                "${trait_vm_generated}/bad_corrupted.c"
        DEPENDS "${trait_vm_generated}/trait_bad/bvm_machine_trait_bad.c"
                tests/corrupt_vm_preload.py VERBATIM)
    list(REMOVE_ITEM trait_vm_outputs
         "${trait_vm_generated}/trait_bad/bvm_machine_trait_bad.c")
    add_custom_command(OUTPUT "${trait_vm_generated}/standalone/package.inc"
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/lizpc"
                "${trait_vm_source}/policy.lizp" --emit package --behavior once
                --trait "${trait_vm_source}/trait.lizp"
                --out-dir "${trait_vm_generated}/standalone"
        DEPENDS "${trait_vm_source}/policy.lizp" "${trait_vm_source}/trait.lizp"
                ${BVM_LIZPC_DEPENDS}
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" VERBATIM)
    add_executable(bvm_trait_vm_test "${trait_vm_source}/test.c" ${trait_vm_outputs}
                   "${trait_vm_generated}/standalone/package.inc"
                   "${trait_vm_generated}/lz_vms.h" "${trait_vm_generated}/bad_corrupted.c")
    target_include_directories(bvm_trait_vm_test PRIVATE "${trait_vm_source}" "${trait_vm_generated}")
    target_include_directories(bvm_trait_vm_test PRIVATE "${trait_vm_generated}/trait_bad")
    target_link_libraries(bvm_trait_vm_test PRIVATE bvm)
    target_compile_options(bvm_trait_vm_test PRIVATE
                           ${bvm_strict_prototype_flags} ${bvm_sanitizer_flags})
    add_test(NAME trait_vm_generated COMMAND bvm_trait_vm_test)
    add_test(NAME lizp_trait_vm_build COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_trait_vm_build)
    set_tests_properties(lizp_trait_vm_build PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_vm_access COMMAND "${Python3_EXECUTABLE}" -B -m unittest
             frontends.lizp.tests.test_vm_access)
    set_tests_properties(lizp_vm_access PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}"
                         ENVIRONMENT "CC=${CMAKE_C_COMPILER}")
    set_tests_properties(native_setup_variants PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    if(BVM_SANITIZERS)
        target_compile_options(bvm_counter PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_runtime_test PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_package_test PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_vm_test PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_admission_adapter PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_lizp_runner PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_setup_sample PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_native_setup_test PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_native_setup_conformance PRIVATE ${bvm_sanitizer_flags})
        target_compile_options(bvm_native_adapter_test PRIVATE ${bvm_sanitizer_flags})
    endif()

    add_test(NAME isa_header COMMAND "${Python3_EXECUTABLE}" "${assembler}" check-header)
    add_test(NAME assembler COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_assembler.py")
    add_test(NAME package_analysis
             COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_package_analysis.py")
    add_test(NAME lizp_frontend
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_frontend)
    add_test(NAME lizp_lowering
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_lower)
    add_test(NAME lizp_package
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_package)
    add_test(NAME lizp_analysis
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_analysis)
    set_tests_properties(lizp_frontend lizp_lowering lizp_package lizp_analysis PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME lizp_commands
             COMMAND "${Python3_EXECUTABLE}" -B
                     "${PROJECT_SOURCE_DIR}/tests/test_lizp_commands.py"
                     "${CMAKE_COMMAND}" "${PROJECT_BINARY_DIR}/lizp-commands")
    add_test(NAME lizp_lsp_syntax
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_lsp_syntax)
    # The language server protocol test needs pygls (frontends/lizp/lsp/requirements.txt);
    # point BVM_LSP_PYTHON at an interpreter that has it. Without pygls it is skipped.
    set(BVM_LSP_PYTHON "${Python3_EXECUTABLE}" CACHE FILEPATH
        "Python with pygls for the Lizp language server test")
    add_test(NAME lizp_lsp
             COMMAND "${BVM_LSP_PYTHON}" -B
                     "${PROJECT_SOURCE_DIR}/frontends/lizp/lsp/tests/test_server.py")
    execute_process(
        COMMAND "${BVM_LSP_PYTHON}" -c
                "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('pygls') else 1)"
        RESULT_VARIABLE bvm_lsp_pygls_status
        OUTPUT_QUIET ERROR_QUIET)
    if(bvm_lsp_pygls_status EQUAL 0)
        add_test(NAME lizp_lsp_composition
                 COMMAND "${BVM_LSP_PYTHON}" -B -m unittest
                         frontends.lizp.tests.test_static_compose.LspCompositionTests
                         frontends.lizp.tests.test_lsp_kconfig.LspKconfigTests)
    else()
        add_test(NAME lizp_lsp_composition
                 COMMAND "${BVM_LSP_PYTHON}" -c "import sys; sys.exit(77)")
    endif()
    set_tests_properties(lizp_lsp_syntax lizp_lsp lizp_lsp_composition PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    set_tests_properties(lizp_lsp lizp_lsp_composition PROPERTIES SKIP_RETURN_CODE 77)
    add_test(NAME lizp_static
             COMMAND "${Python3_EXECUTABLE}" -B -m unittest
                     frontends.lizp.tests.test_scalar
                     frontends.lizp.tests.test_behavior_constants
                     frontends.lizp.tests.test_static_build
                     frontends.lizp.tests.test_static_c_api
                     frontends.lizp.tests.test_static_compose.CompositionTests
                     frontends.lizp.tests.test_static_compose.CMakeCompositionTests
                     frontends.lizp.tests.test_static_declarations
                     frontends.lizp.tests.test_static_macros
                     frontends.lizp.tests.test_static_prelude
                     frontends.lizp.tests.test_static_structures
                     frontends.lizp.tests.test_static_primitives
                     frontends.lizp.tests.test_static_dependencies
                     frontends.lizp.tests.test_static_eval
                     frontends.lizp.tests.test_static_file
                     frontends.lizp.tests.test_static_format
                     frontends.lizp.tests.test_static_instances
                     frontends.lizp.tests.test_static_kconfig
                     frontends.lizp.tests.test_static_nodes
                     frontends.lizp.tests.test_static_schema
                     frontends.lizp.tests.test_static_strings
                     frontends.lizp.tests.test_static_templates)
    set_tests_properties(lizp_static PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
    add_test(NAME admission_conformance
             COMMAND "${Python3_EXECUTABLE}" -B
                     "${PROJECT_SOURCE_DIR}/tests/test_admission_conformance.py"
                     "$<TARGET_FILE:bvm_admission_adapter>")
    add_test(NAME runtime COMMAND bvm_runtime_test)
    add_test(NAME counter COMMAND bvm_counter)
    add_test(NAME package COMMAND bvm_package_test)
    set_tests_properties(package PROPERTIES WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}/spec")
    add_test(NAME lizp_runtime_reference
             COMMAND "${Python3_EXECUTABLE}" -B -c
                     "from tests.lizp_runtime.run import verify_reference; verify_reference()")
    add_test(NAME lizp_runtime
             COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/lizp_runtime/run.py"
                     --runner "$<TARGET_FILE:bvm_lizp_runner>"
                     --output "${PROJECT_BINARY_DIR}/generated/lizp-counter.bvmp")
    set_tests_properties(lizp_runtime_reference lizp_runtime PROPERTIES
                         WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")

    add_subdirectory(samples/host/static)
endif()
