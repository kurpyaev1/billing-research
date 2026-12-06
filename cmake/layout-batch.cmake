# CP-1 stage 12: diagnostic per-operation and fixed-size batch execution.
# Include at the end of cmake/layout-access-branch.cmake, once cpu_layout_calls exists.
# This module does not replace existing executors or alter the tariff contract.
add_library(cpu_layout_batch STATIC cpu/src/layout_batch.cpp)
target_include_directories(cpu_layout_batch PUBLIC cpu/include)
target_link_libraries(cpu_layout_batch PUBLIC cpu_layout_calls)

add_executable(layout_batch_benchmark cpu/benchmarks/layout_batch_benchmark.cpp)
target_link_libraries(layout_batch_benchmark PRIVATE cpu_layout_batch)

if(BUILD_TESTING)
    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_batch_tests cpu/tests/layout_batch_tests.cpp)
    target_link_libraries(layout_batch_tests PRIVATE cpu_layout_batch GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_batch_tests)

    add_test(NAME LayoutBatchSmoke.AoS
        COMMAND layout_batch_benchmark --layout aos --events 256 --passes 2 --trials 1 --rotation 0)
    add_test(NAME LayoutBatchSmoke.SoA
        COMMAND layout_batch_benchmark --layout soa --events 256 --passes 2 --trials 1 --rotation 0)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(run_layout_batch_matrix
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_batch_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-batch.cmake"
    DEPENDS layout_batch_benchmark
    USES_TERMINAL
    VERBATIM
)

# CP-1 stage 13: isolated GCC SIMD and vectorization diagnostics.
include("${CMAKE_CURRENT_LIST_DIR}/layout-simd-diagnostics.cmake")