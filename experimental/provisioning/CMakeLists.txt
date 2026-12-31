cmake_minimum_required(VERSION 3.20)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lz_provision)

get_filename_component(BVM_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
include("${BVM_ROOT}/cmake/bvm_lizpc_depends.cmake")
set(gen "${PROJECT_BINARY_DIR}/lizp")
set(headers "${gen}/lz_properties.h" "${gen}/lz_tables.h" "${gen}/lz_payload.h")
add_custom_command(
  OUTPUT ${headers}
  COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/provision.py"
          "${gen}" --zephyr $<IF:$<BOOL:${CONFIG_LIZP_AUTO_INIT}>,auto,manual>
  DEPENDS provision.py machines.lizp counter.lizp echo.lizp reading.lizp
          behaviors.lizp identity.lizp measure.lizp ${BVM_LIZPC_DEPENDS}
  VERBATIM)
add_custom_target(lz_properties DEPENDS ${headers})
add_dependencies(app lz_properties)
target_include_directories(app PRIVATE . "${gen}" "${BVM_ROOT}/core"
  "${BVM_ROOT}/libraries/std" "${BVM_ROOT}/experimental/native_discovery")
target_sources(app PRIVATE main.c peer.c instances.c startup.c
  "${BVM_ROOT}/core/bvm.c" "${BVM_ROOT}/core/bvm_package.c"
  "${BVM_ROOT}/core/bvm_package_flow.c" "${BVM_ROOT}/core/bvm_sha256.c"
  "${BVM_ROOT}/core/bvm_vm.c")
