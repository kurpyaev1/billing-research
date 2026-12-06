if(NOT EXPERIMENT_BUILD_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "CP-1 SIMD analysis requires Release (got '${EXPERIMENT_BUILD_CONFIG}').")
endif()
foreach(required IN ITEMS EXPERIMENT_PYTHON EXPERIMENT_COMPILER EXPERIMENT_ROOT
        EXPERIMENT_RESULTS_DIR EXPERIMENT_BASE_BINARY EXPERIMENT_BATCH_BINARY
        EXPERIMENT_PROBE_BINARY EXPERIMENT_OBJDUMP EXPERIMENT_NM)
    if(NOT DEFINED ${required} OR "${${required}}" STREQUAL "")
        message(FATAL_ERROR "CP-1 SIMD analysis missing ${required}")
    endif()
endforeach()
execute_process(
    COMMAND "${EXPERIMENT_PYTHON}" "${EXPERIMENT_ROOT}/tools/run-layout-simd-diagnostics.py"
        "--root" "${EXPERIMENT_ROOT}"
        "--results" "${EXPERIMENT_RESULTS_DIR}"
        "--compiler" "${EXPERIMENT_COMPILER}"
        "--objdump" "${EXPERIMENT_OBJDUMP}"
        "--nm" "${EXPERIMENT_NM}"
        "--base-binary" "${EXPERIMENT_BASE_BINARY}"
        "--batch-binary" "${EXPERIMENT_BATCH_BINARY}"
        "--probe-binary" "${EXPERIMENT_PROBE_BINARY}"
        "--cmake-flags" "${EXPERIMENT_CMAKE_FLAGS}"
        "--cmake-release-flags" "${EXPERIMENT_CMAKE_RELEASE_FLAGS}"
    RESULT_VARIABLE status
)
if(NOT status EQUAL 0)
    message(FATAL_ERROR "CP-1 SIMD analysis failed (exit=${status}). Inspect results/simd-*/manifest.txt")
endif()
