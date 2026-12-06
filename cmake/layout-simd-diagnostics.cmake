# CP-1 stage 13: isolated compiler-vectorization inspection.
# Include at the end of cmake/layout-batch.cmake. No existing kernels are replaced.

add_executable(layout_simd_probe
    cpu/experiments/simd_kernels.cpp
    cpu/experiments/simd_probe_check.cpp)
target_compile_features(layout_simd_probe PRIVATE cxx_std_20)

if(BUILD_TESTING)
    add_test(NAME LayoutSimdProbe.Smoke COMMAND layout_simd_probe)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
find_program(CP1_OBJDUMP_EXECUTABLE NAMES objdump REQUIRED)
find_program(CP1_NM_EXECUTABLE NAMES nm REQUIRED)

add_custom_target(run_layout_simd_analysis
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_ROOT=${CMAKE_SOURCE_DIR}"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_OBJDUMP=${CP1_OBJDUMP_EXECUTABLE}"
        "-DEXPERIMENT_NM=${CP1_NM_EXECUTABLE}"
        "-DEXPERIMENT_BASE_BINARY=$<TARGET_FILE:layout_call_benchmark>"
        "-DEXPERIMENT_BATCH_BINARY=$<TARGET_FILE:layout_batch_benchmark>"
        "-DEXPERIMENT_PROBE_BINARY=$<TARGET_FILE:layout_simd_probe>"
        "-DEXPERIMENT_CMAKE_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_CMAKE_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-simd-diagnostics.cmake"
    DEPENDS layout_call_benchmark layout_batch_benchmark layout_simd_probe
    USES_TERMINAL
    VERBATIM
)
# CP-1 stage 13.1: checked scalar and SSE2 SIMD layout comparison.
include("${CMAKE_CURRENT_LIST_DIR}/layout-simd-experiment.cmake")