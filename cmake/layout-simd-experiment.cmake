# CP-1 stage 13.1: checked scalar and explicit 128-bit SSE2 tariff execution.
# Include at the end of cmake/layout-simd-diagnostics.cmake (stage 13).
# Does not change the reference tariff implementation or previously defined targets.

if(NOT CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|amd64|AMD64)$")
    message(FATAL_ERROR "CP-1 stage 13.1 is supported only on x86-64")
endif()
if(NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$")
    message(FATAL_ERROR "CP-1 stage 13.1 requires GCC/Clang overflow builtins")
endif()

add_library(cpu_layout_simd_exp STATIC
    cpu/src/layout_simd_experiment.cpp
    cpu/src/charge_checked_opt.cpp)
target_include_directories(cpu_layout_simd_exp PUBLIC cpu/include)
target_link_libraries(cpu_layout_simd_exp PUBLIC cpu_layout_calls)
target_compile_features(cpu_layout_simd_exp PRIVATE cxx_std_20)
target_compile_options(cpu_layout_simd_exp PRIVATE -msse2)

add_executable(layout_simd_benchmark cpu/benchmarks/layout_simd_benchmark.cpp)
target_link_libraries(layout_simd_benchmark PRIVATE cpu_layout_simd_exp)

# Self-contained regression without GoogleTest. Useful in diagnostic/sanitizer builds.
add_executable(layout_simd_smoke cpu/tests/layout_simd_smoke.cpp)
target_link_libraries(layout_simd_smoke PRIVATE cpu_layout_simd_exp)

if(BUILD_TESTING)
    add_test(NAME LayoutSimdExperiment.Smoke COMMAND layout_simd_smoke)
    add_test(NAME LayoutSimdExperiment.BenchmarkAoSSmoke
        COMMAND layout_simd_benchmark --layout aos --events 256 --passes 2 --trials 1 --rotation 0)
    add_test(NAME LayoutSimdExperiment.BenchmarkSoASmoke
        COMMAND layout_simd_benchmark --layout soa --events 256 --passes 2 --trials 1 --rotation 0)

    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_simd_tests cpu/tests/layout_simd_experiment_tests.cpp)
    target_link_libraries(layout_simd_tests PRIVATE cpu_layout_simd_exp GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_simd_tests)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
find_program(CP1_STAGE131_OBJDUMP NAMES objdump REQUIRED)
add_custom_target(run_layout_simd_matrix
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_simd_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_OBJDUMP=${CP1_STAGE131_OBJDUMP}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-simd-experiment.cmake"
    DEPENDS layout_simd_benchmark layout_simd_smoke
    USES_TERMINAL
    VERBATIM
)
# CP-1 stage 14: pinned multithread scaling on physical cores and SMT.
include("${CMAKE_CURRENT_LIST_DIR}/layout-parallel.cmake")