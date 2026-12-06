# CP-1 stage 12: timed matrix, Linux-native Release only.
if(NOT CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "CP-1 stage 12 requires native Linux")
endif()
if(NOT EXPERIMENT_BUILD_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "CP-1 stage 12 requires Release")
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
        "${CMAKE_CURRENT_LIST_DIR}/../tools/run-layout-batch.py"
        "--executable" "${EXPERIMENT_EXECUTABLE}"
        "--results-dir" "${EXPERIMENT_RESULTS_DIR}"
        "--build-config" "${EXPERIMENT_BUILD_CONFIG}"
        "--compiler" "${EXPERIMENT_COMPILER}"
        "--compiler-version" "${EXPERIMENT_COMPILER_VERSION}"
        "--cxx-flags=${EXPERIMENT_CXX_FLAGS}"
        "--release-flags=${EXPERIMENT_RELEASE_FLAGS}"
        "--runs" "5"
        "--trials" "7"
        "--target-charges" "1000000"
        "--cpu" "auto"
    RESULT_VARIABLE experiment_result
    OUTPUT_VARIABLE experiment_stdout
    ERROR_VARIABLE experiment_stderr
)
message("${experiment_stdout}")
if(NOT "${experiment_result}" STREQUAL "0")
    message(FATAL_ERROR "CP-1 stage 12 failed (${experiment_result}):\n${experiment_stderr}")
endif()
if(NOT "${experiment_stderr}" STREQUAL "")
    message(STATUS "Stage 12 diagnostics:\n${experiment_stderr}")
endif()
