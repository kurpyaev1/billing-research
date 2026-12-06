# CP-1 stage 11: native-Linux gated PMU profiling in Release only.
if(NOT CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "CP-1 stage 11 requires Linux")
endif()
if(NOT EXPERIMENT_BUILD_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "CP-1 stage 11 requires Release")
endif()
foreach(required IN ITEMS EXPERIMENT_EXECUTABLE EXPERIMENT_RESULTS_DIR EXPERIMENT_PYTHON)
    if(NOT DEFINED ${required} OR "${${required}}" STREQUAL "")
        message(FATAL_ERROR "Missing ${required}")
    endif()
endforeach()
if(NOT EXISTS "${EXPERIMENT_EXECUTABLE}" OR NOT EXISTS "${EXPERIMENT_PYTHON}")
    message(FATAL_ERROR "Benchmark executable or Python interpreter is missing")
endif()

file(MAKE_DIRECTORY "${EXPERIMENT_RESULTS_DIR}")
file(LOCK "${EXPERIMENT_RESULTS_DIR}/.layout-benchmark.lock"
    GUARD PROCESS TIMEOUT 0 RESULT_VARIABLE lock_result)
if(NOT "${lock_result}" STREQUAL "0")
    message(FATAL_ERROR "Another CP-1 benchmark holds the lock: ${lock_result}")
endif()

execute_process(
    COMMAND "${EXPERIMENT_PYTHON}"
        "${CMAKE_CURRENT_LIST_DIR}/../tools/run-layout-access-branch.py"
        "--executable" "${EXPERIMENT_EXECUTABLE}"
        "--results-dir" "${EXPERIMENT_RESULTS_DIR}"
        "--build-config" "${EXPERIMENT_BUILD_CONFIG}"
        "--compiler" "${EXPERIMENT_COMPILER}"
        "--compiler-version" "${EXPERIMENT_COMPILER_VERSION}"
        "--cxx-flags=${EXPERIMENT_CXX_FLAGS}"
        "--release-flags=${EXPERIMENT_RELEASE_FLAGS}"
        "--runs" "5"
        "--memory-runs" "3"
        "--target-charges" "10000000"
        "--extra-memory" "auto"
    RESULT_VARIABLE experiment_result
    OUTPUT_VARIABLE experiment_stdout
    ERROR_VARIABLE experiment_stderr
)
message("${experiment_stdout}")
if(NOT "${experiment_result}" STREQUAL "0")
    message(FATAL_ERROR "CP-1 stage 11 failed (${experiment_result}):\n${experiment_stderr}")
endif()
if(NOT "${experiment_stderr}" STREQUAL "")
    message(STATUS "Stage 11 diagnostics:\n${experiment_stderr}")
endif()
