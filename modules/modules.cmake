# Zephyr loads module_ext_root before Kconfig. Withdraw the old editor
# database here, so even a failed resolution cannot advertise a stale image.
include("${CMAKE_CURRENT_LIST_DIR}/../cmake/bvm_lizpc.cmake")
_bvm_lizpc_withdraw_commands()
include("${CMAKE_CURRENT_LIST_DIR}/../cmake/bvm_zephyr_kconfig.cmake")
bvm_zephyr_kconfig_prepare_snapshot()
