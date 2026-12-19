cmake_minimum_required(VERSION 3.20)

project(BillingCpuResearch LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(CTest)
option(BILLING_DEMO_STATIC "Link the demo with its runtime libraries" ON)

if(WIN32)
    if(NOT MINGW OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR
       NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
        message(FATAL_ERROR "Use the MinGW-w64 UCRT64 GCC toolchain (x86-64)")
    endif()
else()
    # Full research suite, including Linux perf and hardware-specific targets.
    # Optional environment check. Measurement programs live in cpu/benchmarks/.
    add_executable(cpu_probe src/cpu_probe.cpp)

    # Shared reference calculation.
    add_library(cpu_tariff STATIC cpu/src/tariff.cpp)
    target_include_directories(cpu_tariff PUBLIC cpu/include)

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
endif()

# Interactive teaching mode uses the same executors as the experiments.
add_executable(billing_demo
    src/demo/main.cpp
    src/demo/hardware.cpp
    src/demo/experiments.cpp
    src/demo/quiz.cpp
)
if(WIN32)
    # Compile the same executors without configuring the Linux acquisition tools.
    target_sources(billing_demo PRIVATE
        cpu/src/tariff.cpp cpu/src/layout.cpp cpu/src/layout_call_experiment.cpp
        cpu/src/charge_fields_diagnostic.cpp cpu/src/layout_access_branch.cpp
        cpu/src/charge_checked_opt.cpp cpu/src/layout_simd_experiment.cpp
        cpu/src/layout_parallel_experiment.cpp)
    target_include_directories(billing_demo PRIVATE cpu/include)
    target_compile_definitions(billing_demo PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN _WIN32_WINNT=0x0A00)
    target_compile_options(billing_demo PRIVATE -msse2 -finput-charset=UTF-8 -fexec-charset=UTF-8)
else()
    target_link_libraries(billing_demo PRIVATE cpu_access_branch cpu_layout_parallel_exp)
endif()
if(BILLING_DEMO_STATIC)
    target_link_options(billing_demo PRIVATE -static)
endif()

if(BUILD_TESTING)
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    if(TARGET run_layout_final_validation)
        add_dependencies(run_layout_final_validation billing_demo)
    endif()
    foreach(scenario IN ITEMS menu formula invalid layout locality branch simd threads single_cpu quiz hardware working_set portable)
        add_test(NAME BillingDemo.${scenario}
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/cpu/tests/demo_cli.py"
                    "$<TARGET_FILE:billing_demo>" "${scenario}")
        set_tests_properties(BillingDemo.${scenario} PROPERTIES TIMEOUT 30)
    endforeach()
endif()
