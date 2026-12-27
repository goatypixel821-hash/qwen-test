cmake_minimum_required(VERSION 3.16)

# Vendored components live in the run-box image. No registry download.
set(EXTRA_COMPONENT_DIRS "/opt/pocket-os/components")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(MINIMAL_BUILD ON)
project(qemu_hello)
