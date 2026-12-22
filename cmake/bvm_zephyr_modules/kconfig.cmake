# Selected by the module-extension hook only for Zephyr's Kconfig include.
# Keep the upstream include in the caller's scope for its configure outputs.
list(REMOVE_ITEM CMAKE_MODULE_PATH "${CMAKE_CURRENT_LIST_DIR}")
_bvm_lizp_kconfig_begin_environment()
include("${ZEPHYR_BASE}/cmake/modules/kconfig.cmake")
_bvm_lizp_kconfig_end_environment()
