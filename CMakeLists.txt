cmake_minimum_required(VERSION 3.20)

project(BillingCpuResearch LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Original environment probe remains unchanged.
add_executable(cpu_probe src/main.cpp)

# Reference calculation. This library and its financial semantics are unchanged.
add_library(cpu_tariff STATIC cpu/src/tariff.cpp)
target_include_directories(cpu_tariff PUBLIC cpu/include)

include(CTest)

if(BUILD_TESTING)
    # Debian 13: sudo apt install libgtest-dev
    find_package(GTest CONFIG REQUIRED)

    add_executable(tariff_tests cpu/tests/tariff_tests.cpp)
    target_link_libraries(tariff_tests PRIVATE cpu_tariff GTest::gtest_main)

    # Register each TEST(...) in CTest, not just the executable.
    include(GoogleTest)
    gtest_discover_tests(tariff_tests)
endif()

include(cmake/layout-targets.cmake)
