# CP-1 stage 08 only: compare memory layout and scalar-call ABI.
# Include at the end of cmake/layout-targets.cmake, after cpu_layout is defined.
# No existing CPU executors or experiment targets are changed.
add_library(cpu_layout_calls STATIC
    cpu/src/layout_call_experiment.cpp
    cpu/src/charge_fields_diagnostic.cpp
)
target_include_directories(cpu_layout_calls PUBLIC cpu/include)
target_link_libraries(cpu_layout_calls PUBLIC cpu_layout)

add_executable(layout_call_benchmark cpu/benchmarks/layout_call_benchmark.cpp)
target_link_libraries(layout_call_benchmark PRIVATE cpu_layout_calls)

if(BUILD_TESTING)
    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_call_tests cpu/tests/layout_call_experiment_tests.cpp)
    target_link_libraries(layout_call_tests PRIVATE cpu_layout_calls GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_call_tests)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(run_layout_call_matrix
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_call_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_CXX_FLAGS_RELEASE=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-call-matrix.cmake"
    DEPENDS layout_call_benchmark
    USES_TERMINAL
    VERBATIM
)

# CP-1 stage 09: PMU profiling of AoS-values and SoA-values.
include("${CMAKE_CURRENT_LIST_DIR}/layout-call-perf.cmake")
