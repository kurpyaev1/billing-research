# Linux-only, Release-only PMU experiment. Uses the same project lock as stage 06.
if(NOT CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "Hardware profiling target requires Linux")
endif()
if(NOT BENCHMARK_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "Hardware profiling requires Release (got '${BENCHMARK_CONFIG}')")
endif()
if(NOT DEFINED BENCHMARK_EXECUTABLE OR NOT EXISTS "${BENCHMARK_EXECUTABLE}")
    message(FATAL_ERROR "Benchmark binary is missing")
endif()
if(NOT DEFINED BENCHMARK_PYTHON OR NOT EXISTS "${BENCHMARK_PYTHON}")
    message(FATAL_ERROR "Python3 interpreter is missing")
endif()
if(NOT DEFINED BENCHMARK_RESULTS_DIR OR BENCHMARK_RESULTS_DIR STREQUAL "")
    message(FATAL_ERROR "Benchmark results directory is missing")
endif()

file(MAKE_DIRECTORY "${BENCHMARK_RESULTS_DIR}")
file(LOCK "${BENCHMARK_RESULTS_DIR}/.layout-benchmark.lock"
    GUARD PROCESS TIMEOUT 0 RESULT_VARIABLE lock_result)
if(NOT lock_result STREQUAL "0")
    message(FATAL_ERROR "Another layout experiment is running: ${lock_result}")
endif()

execute_process(
    COMMAND "${BENCHMARK_PYTHON}"
        "${CMAKE_CURRENT_LIST_DIR}/../tools/run-layout-perf.py"
        --executable "${BENCHMARK_EXECUTABLE}"
        --results-dir "${BENCHMARK_RESULTS_DIR}"
        --config "${BENCHMARK_CONFIG}"
        --compiler "${BENCHMARK_COMPILER}"
        --compiler-id "${BENCHMARK_COMPILER_ID}"
        --compiler-version "${BENCHMARK_COMPILER_VERSION}"
        "--cxx-flags=${BENCHMARK_CXX_FLAGS}"
        "--release-flags=${BENCHMARK_CXX_FLAGS_RELEASE}"
        --events 1000000
        --passes 100
        --runs 3
    RESULT_VARIABLE run_result
    OUTPUT_VARIABLE run_output
    ERROR_VARIABLE run_error
)
if(NOT run_result STREQUAL "0")
    message(FATAL_ERROR "Hardware profiling failed (${run_result}):\n${run_output}\n${run_error}")
endif()
message(STATUS "${run_output}")
if(NOT run_error STREQUAL "")
    message(WARNING "Profiling diagnostics:\n${run_error}")
endif()
