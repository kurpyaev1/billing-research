# CP-1 stage 14: pinned multithread scaling (Ivy Bridge, x86-64 Linux).
# Include at the end of the EXISTING cmake/layout-simd-experiment.cmake.
# Previously defined targets, algorithms, and results are unchanged.
if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
   NOT CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|amd64|AMD64)$")
    message(FATAL_ERROR "CP-1 stage 14 requires Linux x86-64")
endif()

find_package(Threads REQUIRED)
find_package(Python3 COMPONENTS Interpreter REQUIRED)

add_library(cpu_layout_parallel_exp STATIC cpu/src/layout_parallel_experiment.cpp)
target_include_directories(cpu_layout_parallel_exp PUBLIC cpu/include)
target_link_libraries(cpu_layout_parallel_exp PUBLIC cpu_layout_simd_exp Threads::Threads)
target_compile_features(cpu_layout_parallel_exp PUBLIC cxx_std_20)
target_compile_options(cpu_layout_parallel_exp PRIVATE -msse2)

add_executable(layout_parallel_benchmark cpu/benchmarks/layout_parallel_benchmark.cpp)
target_link_libraries(layout_parallel_benchmark PRIVATE cpu_layout_parallel_exp)

# Self-contained regression; doesn't require GoogleTest to execute.
add_executable(layout_parallel_smoke cpu/tests/layout_parallel_smoke.cpp)
target_link_libraries(layout_parallel_smoke PRIVATE cpu_layout_parallel_exp)

if(BUILD_TESTING)
    add_test(NAME LayoutParallel.Smoke COMMAND layout_parallel_smoke)
    add_test(NAME LayoutParallel.BenchmarkSmoke
        COMMAND layout_parallel_benchmark
            --layout aos --kernel simd --profile two_cores
            --events 256 --passes 2 --cpus 0,1 --pin 0)

    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_parallel_tests cpu/tests/layout_parallel_tests.cpp)
    target_link_libraries(layout_parallel_tests PRIVATE
        cpu_layout_parallel_exp GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_parallel_tests)
endif()

add_custom_target(run_layout_parallel_matrix
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_parallel_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-parallel.cmake"
    DEPENDS layout_parallel_benchmark layout_parallel_smoke
    USES_TERMINAL
    VERBATIM
)
# Stage 15 validates the complete test suite; omit it in builds without tests.
if(BUILD_TESTING)
    include("${CMAKE_CURRENT_LIST_DIR}/layout-final-validation.cmake")
endif()