cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(lizp_static_zephyr_sample)

lizp_static_sources(schema.lizp)
target_sources(app PRIVATE src/main.c)
