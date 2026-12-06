# CP-1 stage 09: gated PMU profiling of the two scalar-value executors.
# Include at the end of cmake/layout-call-experiment.cmake, once cpu_layout_calls
# has been defined. Existing experiments and financial semantics stay unchanged.
add_executable(layout_call_perf_benchmark cpu/benchmarks/layout_call_perf_benchmark.cpp)
target_link_libraries(layout_call_perf_benchmark PRIVATE cpu_layout_calls)

if(BUILD_TESTING)
    add_test(NAME LayoutCallPerf.AoSValuesSmoke
        COMMAND layout_call_perf_benchmark --variant aos_values --events 10000 --passes 2)
    add_test(NAME LayoutCallPerf.SoAValuesSmoke
        COMMAND layout_call_perf_benchmark --variant soa_values --events 10000 --passes 2)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(run_layout_call_perf
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_call_perf_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-call-perf.cmake"
    DEPENDS layout_call_perf_benchmark
    USES_TERMINAL
    VERBATIM
)

# CP-1 stage 10: cache hierarchy and working-set experiment.
include("${CMAKE_CURRENT_LIST_DIR}/layout-cache-sweep.cmake")