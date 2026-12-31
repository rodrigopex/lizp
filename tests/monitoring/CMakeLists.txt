cmake_minimum_required(VERSION 3.20)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(bvm_monitoring_timing)
find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
get_filename_component(root "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
include("${root}/cmake/bvm_lizpc.cmake")
set(sample "${root}/samples/host/monitoring")
set(out "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(contract "${out}/machine-contract.lizp")
set(machine "${out}/bvm_machine_monitoring.c")
set(update "${out}/replacement/package.inc")
bvm_lizpc(
    OUTPUT "${machine}" "${out}/bvm_machine_monitoring.h" "${contract}"
    ARGS "${sample}/machine.lizp" --emit vm --trait "${sample}/trait.lizp"
         --behavior-source "${sample}/factory.lizp" --known-behavior-source "${sample}/update.lizp"
         --declarations board_api.h --export-machine-contract --out-dir "${out}"
    INPUTS "${sample}/machine.lizp" "${sample}/trait.lizp" "${sample}/factory.lizp" "${sample}/update.lizp")
bvm_lizpc(OUTPUT "${out}/lz_vms.h"
    ARGS "${sample}/machine.lizp" --emit vm-access --out-dir "${out}"
    INPUTS "${sample}/machine.lizp")
bvm_lizpc(OUTPUT "${update}"
    ARGS "${sample}/update.lizp" --emit package --machine-contract "${contract}" --out-dir "${out}/replacement"
    INPUTS "${sample}/update.lizp" "${contract}")
target_sources(app PRIVATE main.c "${machine}" "${out}/lz_vms.h" "${update}"
    "${root}/core/bvm.c" "${root}/core/bvm_package.c" "${root}/core/bvm_package_flow.c"
    "${root}/core/bvm_sha256.c" "${root}/core/bvm_vm.c")
target_include_directories(app PRIVATE "${sample}" "${out}" "${root}/core" "${root}/libraries/std")
target_compile_definitions(app PRIVATE BVM_FLAT_ADDRESS_SPACE=1 MONITOR_LAYOUT_B=0)
