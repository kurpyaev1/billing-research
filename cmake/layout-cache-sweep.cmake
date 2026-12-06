# CP-1 stage 10: working-set sweep for AoS-values / SoA-values.
# Include at the end of cmake/layout-call-perf.cmake.
# All earlier experiment targets and financial semantics stay unchanged.
add_executable(layout_cache_sweep_benchmark cpu/benchmarks/layout_cache_sweep_benchmark.cpp)
target_link_libraries(layout_cache_sweep_benchmark PRIVATE cpu_layout_calls)

if(BUILD_TESTING)
    add_test(NAME LayoutCacheSweep.AoSValuesSmoke
        COMMAND layout_cache_sweep_benchmark --variant aos_values --events 256 --passes 2)
    add_test(NAME LayoutCacheSweep.SoAValuesSmoke
        COMMAND layout_cache_sweep_benchmark --variant soa_values --events 256 --passes 2)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(run_layout_cache_sweep
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_cache_sweep_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-cache-sweep.cmake"
    DEPENDS layout_cache_sweep_benchmark
    USES_TERMINAL
    VERBATIM
)

# CP-1 stage 11: memory-access locality and branch distribution.
include("${CMAKE_CURRENT_LIST_DIR}/layout-access-branch.cmake")
