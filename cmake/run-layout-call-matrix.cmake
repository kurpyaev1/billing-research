if(NOT EXPERIMENT_BUILD_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "CP-1 layout-call experiment requires Release")
endif()
if(NOT CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "CP-1 layout-call experiment requires Linux")
endif()
foreach(required IN ITEMS EXPERIMENT_EXECUTABLE EXPERIMENT_RESULTS_DIR EXPERIMENT_PYTHON)
    if(NOT DEFINED ${required} OR "${${required}}" STREQUAL "")
        message(FATAL_ERROR "Missing ${required}")
    endif()
endforeach()

file(MAKE_DIRECTORY "${EXPERIMENT_RESULTS_DIR}")
# Same lock used by stage-06/07 launch scripts. No simultaneous research runs.
file(LOCK "${EXPERIMENT_RESULTS_DIR}/.layout-benchmark.lock"
    GUARD PROCESS TIMEOUT 0 RESULT_VARIABLE lock_result)
if(NOT "${lock_result}" STREQUAL "0")
    message(FATAL_ERROR "Another CP-1 experiment already holds the results lock: ${lock_result}")
endif()

execute_process(
    COMMAND "${EXPERIMENT_PYTHON}" "${CMAKE_CURRENT_LIST_DIR}/../tools/run-layout-call-matrix.py"
        "--executable" "${EXPERIMENT_EXECUTABLE}"
        "--results" "${EXPERIMENT_RESULTS_DIR}"
        "--compiler" "${EXPERIMENT_COMPILER}"
        "--compiler-version" "${EXPERIMENT_COMPILER_VERSION}"
        "--cxx-flags" "${EXPERIMENT_CXX_FLAGS}"
        "--release-flags" "${EXPERIMENT_CXX_FLAGS_RELEASE}"
    RESULT_VARIABLE experiment_result
    OUTPUT_VARIABLE experiment_stdout
    ERROR_VARIABLE experiment_stderr
)
message("${experiment_stdout}")
if(NOT "${experiment_result}" STREQUAL "0")
    message(FATAL_ERROR "Layout-call matrix failed (${experiment_result}): ${experiment_stderr}")
endif()
if(NOT "${experiment_stderr}" STREQUAL "")
    message(STATUS "Experiment diagnostics: ${experiment_stderr}")
endif()
