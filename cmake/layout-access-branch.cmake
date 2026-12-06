# CP-1 stage 11: locality and branch-distribution experiments.
# Include at the end of cmake/layout-cache-sweep.cmake, once cpu_layout_calls exists.
# No existing experiment implementation or tariff contract is changed.
add_library(cpu_access_branch STATIC cpu/src/layout_access_branch.cpp)
target_include_directories(cpu_access_branch PUBLIC cpu/include)
target_link_libraries(cpu_access_branch PUBLIC cpu_layout_calls)

add_executable(layout_access_branch_benchmark cpu/benchmarks/layout_access_branch_benchmark.cpp)
target_link_libraries(layout_access_branch_benchmark PRIVATE cpu_access_branch)

if(BUILD_TESTING)
    find_package(GTest CONFIG REQUIRED)
    add_executable(layout_access_branch_tests cpu/tests/layout_access_branch_tests.cpp)
    target_link_libraries(layout_access_branch_tests PRIVATE cpu_access_branch GTest::gtest_main)
    include(GoogleTest)
    gtest_discover_tests(layout_access_branch_tests)

    add_test(NAME LayoutAccessBranchSmoke.AoSDirect
        COMMAND layout_access_branch_benchmark --experiment locality --layout aos --mode direct --events 256 --passes 2)
    add_test(NAME LayoutAccessBranchSmoke.AoSIndexed
        COMMAND layout_access_branch_benchmark --experiment locality --layout aos --mode indexed --events 256 --passes 2)
    add_test(NAME LayoutAccessBranchSmoke.SoAShuffled
        COMMAND layout_access_branch_benchmark --experiment locality --layout soa --mode shuffled --events 256 --passes 2)
    add_test(NAME LayoutAccessBranchSmoke.BranchAlternating
        COMMAND layout_access_branch_benchmark --experiment branch --layout aos --mode alternating --events 256 --passes 2)
    add_test(NAME LayoutAccessBranchSmoke.BranchShuffled50
        COMMAND layout_access_branch_benchmark --experiment branch --layout aos --mode shuffled50 --events 256 --passes 2)
endif()

find_package(Python3 COMPONENTS Interpreter REQUIRED)
add_custom_target(run_layout_access_branch
    COMMAND "${CMAKE_COMMAND}"
        "-DEXPERIMENT_EXECUTABLE=$<TARGET_FILE:layout_access_branch_benchmark>"
        "-DEXPERIMENT_BUILD_CONFIG=$<CONFIG>"
        "-DEXPERIMENT_RESULTS_DIR=${CMAKE_SOURCE_DIR}/results"
        "-DEXPERIMENT_PYTHON=${Python3_EXECUTABLE}"
        "-DEXPERIMENT_COMPILER=${CMAKE_CXX_COMPILER}"
        "-DEXPERIMENT_COMPILER_VERSION=${CMAKE_CXX_COMPILER_VERSION}"
        "-DEXPERIMENT_CXX_FLAGS=${CMAKE_CXX_FLAGS}"
        "-DEXPERIMENT_RELEASE_FLAGS=${CMAKE_CXX_FLAGS_RELEASE}"
        -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-access-branch.cmake"
    DEPENDS layout_access_branch_benchmark
    USES_TERMINAL
    VERBATIM
)
# CP-1 stage 12: batch execution and dispatch-granularity experiment.
include("${CMAKE_CURRENT_LIST_DIR}/layout-batch.cmake")