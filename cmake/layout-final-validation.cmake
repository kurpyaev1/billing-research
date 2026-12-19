# CP-1 stage 15: Release regression, archived evidence audit, repeatability.
# Include at the end of the EXISTING cmake/layout-parallel.cmake (stage 14).
# Does not change the calculation functions or any previous benchmark.
if(NOT BUILD_TESTING)
    message(FATAL_ERROR "CP-1 stage 15 requires BUILD_TESTING=ON")
endif()
find_package(Python3 COMPONENTS Interpreter REQUIRED)

# Build all test binaries before running CTest. This avoids starting a nested
# Ninja build from an already running Ninja custom target.
add_custom_target(run_layout_final_validation
    COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_SOURCE_DIR}/tools/run-stage15-validation.py"
        --root "${CMAKE_SOURCE_DIR}"
        --build "${CMAKE_BINARY_DIR}"
        --skip-build
    DEPENDS
        tariff_tests layout_tests layout_call_tests
        layout_benchmark layout_call_benchmark
        layout_call_perf_benchmark layout_cache_sweep_benchmark
        layout_access_branch_tests layout_access_branch_benchmark
        layout_batch_tests layout_batch_benchmark layout_simd_probe
        layout_simd_tests layout_simd_smoke layout_simd_benchmark
        layout_parallel_tests layout_parallel_smoke layout_parallel_benchmark
    USES_TERMINAL
    VERBATIM
)
