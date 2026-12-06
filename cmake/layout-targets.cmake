# CP-1 only: two layout executors and a separate benchmark.
# Include after cpu_tariff is defined in the top-level CMakeLists.txt.
add_library(cpu_layout STATIC cpu/src/layout.cpp)
target_include_directories(cpu_layout PUBLIC cpu/include)
target_link_libraries(cpu_layout PUBLIC cpu_tariff)

add_executable(layout_benchmark cpu/benchmarks/layout_benchmark.cpp)
target_link_libraries(layout_benchmark PRIVATE cpu_layout)

# Build the benchmark if necessary, then launch the CMake script.
# The script checks Release, runs the benchmark, and saves its CSV.
add_custom_target(run_layout_benchmark
    COMMAND "${CMAKE_COMMAND}"
        "-DBENCHMARK_EXECUTABLE=$<TARGET_FILE:layout_benchmark>"
        "-DBENCHMARK_CONFIG=$<CONFIG>"
        "-DBENCHMARK_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DBENCHMARK_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DBENCHMARK_COMPILER_ID=${CMAKE_CXX_COMPILER_ID}"
        "-DBENCHMARK_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DBENCHMARK_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DBENCHMARK_CXX_FLAGS_RELEASE=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-benchmark.cmake"
    DEPENDS layout_benchmark
    USES_TERMINAL
    VERBATIM
)

if(BUILD_TESTING)
    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_tests cpu/tests/layout_tests.cpp)
    target_link_libraries(layout_tests PRIVATE cpu_layout GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_tests)
endif()

# Report existing measurement results without launching another benchmark.
find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(analyze_layout_benchmark
    COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_SOURCE_DIR}/tools/analyze-layout.py"
        "${CMAKE_SOURCE_DIR}/results"
    USES_TERMINAL
    VERBATIM
)

# Matrix: 4 dataset sizes x 3 fresh benchmark processes x 7 paired trials.
# Not part of `all`: a normal Build never starts measurements.
add_custom_target(run_layout_matrix
    COMMAND "${CMAKE_COMMAND}"
        "-DBENCHMARK_EXECUTABLE=$<TARGET_FILE:layout_benchmark>"
        "-DBENCHMARK_CONFIG=$<CONFIG>"
        "-DBENCHMARK_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DBENCHMARK_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DBENCHMARK_COMPILER_ID=${CMAKE_CXX_COMPILER_ID}"
        "-DBENCHMARK_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DBENCHMARK_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DBENCHMARK_CXX_FLAGS_RELEASE=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-matrix.cmake"
    DEPENDS layout_benchmark
    USES_TERMINAL
    VERBATIM
)

# Independent from collection: analyzes the newest matrix already on disk.
add_custom_target(analyze_layout_matrix
    COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_SOURCE_DIR}/tools/analyze-layout.py"
        --matrix "${CMAKE_SOURCE_DIR}/results"
    USES_TERMINAL
    VERBATIM
)

# CP-1 stage 07: hardware events for each layout, not part of the default build.
# Does not change the existing benchmarks, their CSV format, or their targets.
add_custom_target(run_layout_perf
    COMMAND "${CMAKE_COMMAND}"
        "-DBENCHMARK_EXECUTABLE=$<TARGET_FILE:layout_benchmark>"
        "-DBENCHMARK_CONFIG=$<CONFIG>"
        "-DBENCHMARK_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DBENCHMARK_PYTHON=${Python3_EXECUTABLE}"
        "-DBENCHMARK_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DBENCHMARK_COMPILER_ID=${CMAKE_CXX_COMPILER_ID}"
        "-DBENCHMARK_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DBENCHMARK_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DBENCHMARK_CXX_FLAGS_RELEASE=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-perf.cmake"
    DEPENDS layout_benchmark
    USES_TERMINAL
    VERBATIM
)
# CP-1: experimental AoS/SoA comparison with reference and value arguments.
include("${CMAKE_CURRENT_LIST_DIR}/layout-call-experiment.cmake")