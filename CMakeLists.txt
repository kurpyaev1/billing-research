cmake_minimum_required(VERSION 3.20)

project(BillingCpuResearch LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Optional environment check. Measurement programs live in cpu/benchmarks/.
add_executable(cpu_probe src/cpu_probe.cpp)

# Shared reference calculation.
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

# Interactive teaching mode uses the same executors as the experiments.
add_executable(billing_demo
    src/demo/main.cpp
    src/demo/experiments.cpp
    src/demo/quiz.cpp
)
target_link_libraries(billing_demo PRIVATE cpu_access_branch cpu_layout_parallel_exp)

if(BUILD_TESTING)
    add_dependencies(run_layout_final_validation billing_demo)
    foreach(scenario IN ITEMS menu formula invalid layout locality branch simd threads single_cpu quiz)
        add_test(NAME BillingDemo.${scenario}
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/cpu/tests/demo_cli.py"
                    "$<TARGET_FILE:billing_demo>" "${scenario}")
        set_tests_properties(BillingDemo.${scenario} PROPERTIES TIMEOUT 30)
    endforeach()
endif()
