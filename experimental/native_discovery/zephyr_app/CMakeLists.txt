cmake_minimum_required(VERSION 3.20)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lizp_discovery)

get_filename_component(repo "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
set(gen "${PROJECT_BINARY_DIR}/interface")
set(BVM_ROOT "${repo}")
include("${repo}/cmake/bvm_lizpc_depends.cmake")
add_custom_command(
  OUTPUT "${gen}/bindings.c" "${gen}/bindings.h" "${gen}/bvm_machine_board.c"
         "${gen}/bvm_machine_board.h" "${gen}/lz_vms.h" "${gen}/vm_resources.json"
         "${gen}/board.manifest.json" "${gen}/board.lizp" "${gen}/trait.lizp"
  COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/build_interface.py"
          "${PROJECT_BINARY_DIR}" --sdk "${ZEPHYR_SDK_INSTALL_DIR}"
  DEPENDS build_interface.py scan.py imports.py ../discover.py ../generate.py
          imports.lizp policy.lizp machine.lizp board_api.h probe.c ${BVM_LIZPC_DEPENDS}
          "${PROJECT_BINARY_DIR}/compile_commands.json"
          "${PROJECT_BINARY_DIR}/zephyr/include/generated/zephyr/autoconf.h"
  DEPFILE "${gen}/headers.d"
  VERBATIM)
add_custom_target(discovery_bindings DEPENDS "${gen}/bindings.c")
add_dependencies(discovery_bindings zephyr_generated_headers)
add_dependencies(app discovery_bindings)
target_include_directories(app PRIVATE . "${gen}" "${repo}/core" "${repo}/libraries/std")
target_sources(app PRIVATE probe.c main.c "${gen}/bindings.c" "${gen}/bvm_machine_board.c"
  "${repo}/core/bvm.c" "${repo}/core/bvm_package.c" "${repo}/core/bvm_package_flow.c"
  "${repo}/core/bvm_sha256.c" "${repo}/core/bvm_vm.c")
