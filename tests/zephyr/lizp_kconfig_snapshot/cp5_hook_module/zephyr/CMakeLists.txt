# Only a test module. CP6 will call the finalizer after preflighting Lizp inputs.
cmake_language(DEFER DIRECTORY "${APPLICATION_SOURCE_DIR}" CALL bvm_zephyr_kconfig_verify_snapshot)
