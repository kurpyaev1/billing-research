# Single-run executor invoked by run_layout_benchmark and run_layout_matrix.
# One invocation runs exactly one independent benchmark process.

if(NOT BENCHMARK_CONFIG STREQUAL "Release")
    message(FATAL_ERROR
        "Benchmark requires Release, got '${BENCHMARK_CONFIG}'.")
endif()

if(NOT DEFINED BENCHMARK_EXECUTABLE OR
   NOT EXISTS "${BENCHMARK_EXECUTABLE}")
    message(FATAL_ERROR "Benchmark executable not found: ${BENCHMARK_EXECUTABLE}")
endif()
if(NOT DEFINED BENCHMARK_RESULTS_DIR OR
   BENCHMARK_RESULTS_DIR STREQUAL "")
    message(FATAL_ERROR "BENCHMARK_RESULTS_DIR was not specified")
endif()

# Existing target remains backwards-compatible: 1,000,000 events, 7 trials.
if(NOT DEFINED BENCHMARK_EVENTS)
    set(BENCHMARK_EVENTS 1000000)
endif()
if(NOT DEFINED BENCHMARK_TRIALS)
    set(BENCHMARK_TRIALS 7)
endif()
if(NOT BENCHMARK_EVENTS MATCHES "^[0-9]+$" OR
   BENCHMARK_EVENTS LESS 10000 OR
   BENCHMARK_EVENTS GREATER 10000000)
    message(FATAL_ERROR "BENCHMARK_EVENTS must be an integer 10000..10000000")
endif()
if(NOT BENCHMARK_TRIALS MATCHES "^[0-9]+$" OR
   BENCHMARK_TRIALS LESS 1 OR
   BENCHMARK_TRIALS GREATER 100)
    message(FATAL_ERROR "BENCHMARK_TRIALS must be an integer 1..100")
endif()

file(MAKE_DIRECTORY "${BENCHMARK_RESULTS_DIR}")
file(LOCK "${BENCHMARK_RESULTS_DIR}/.layout-benchmark.lock"
    GUARD PROCESS TIMEOUT 0 RESULT_VARIABLE lock_result)
if(NOT lock_result STREQUAL "0")
    message(FATAL_ERROR "Another benchmark is running in this directory: ${lock_result}")
endif()

if(DEFINED BENCHMARK_FILE_STEM)
    # Controlled names for matrix runs: e.g. layout-100000-run02.
    if(NOT BENCHMARK_FILE_STEM MATCHES "^[A-Za-z0-9_-]+$")
        message(FATAL_ERROR "Invalid BENCHMARK_FILE_STEM: ${BENCHMARK_FILE_STEM}")
    endif()
    set(base "${BENCHMARK_RESULTS_DIR}/${BENCHMARK_FILE_STEM}")
    if(EXISTS "${base}.csv" OR EXISTS "${base}.txt")
        message(FATAL_ERROR "Refusing to overwrite existing run: ${base}")
    endif()
else()
    string(TIMESTAMP stamp "%Y%m%d-%H%M%S" UTC)
    set(base "${BENCHMARK_RESULTS_DIR}/layout-${stamp}")
    set(suffix 1)
    while(EXISTS "${base}.csv" OR EXISTS "${base}.txt")
        set(base "${BENCHMARK_RESULTS_DIR}/layout-${stamp}-${suffix}")
        math(EXPR suffix "${suffix} + 1")
    endwhile()
endif()
set(csv_file "${base}.csv")
set(info_file "${base}.txt")

string(TIMESTAMP started_utc "%Y-%m-%dT%H:%M:%SZ" UTC)
execute_process(
    COMMAND "${BENCHMARK_EXECUTABLE}" "${BENCHMARK_EVENTS}" "${BENCHMARK_TRIALS}"
    OUTPUT_FILE "${csv_file}"
    ERROR_VARIABLE benchmark_stderr
    RESULT_VARIABLE benchmark_result
)
if(NOT benchmark_result STREQUAL "0")
    file(REMOVE "${csv_file}")
    message(FATAL_ERROR
        "Benchmark failed (${benchmark_result}). CSV removed.\n${benchmark_stderr}")
endif()

# Check structure before accepting CSV; Python performs further validation.
file(STRINGS "${csv_file}" csv_lines)
list(LENGTH csv_lines actual_lines)
math(EXPR expected_lines "1 + 2 * ${BENCHMARK_TRIALS}")
if(NOT actual_lines EQUAL expected_lines)
    file(REMOVE "${csv_file}")
    message(FATAL_ERROR
        "Unexpected CSV line count ${actual_lines}; expected ${expected_lines}")
endif()
list(GET csv_lines 0 actual_header)
set(expected_header "layout,events,trial,elapsed_ns,events_per_second,fingerprint")
if(NOT actual_header STREQUAL expected_header)
    file(REMOVE "${csv_file}")
    message(FATAL_ERROR "Unexpected CSV header: '${actual_header}'")
endif()

string(TIMESTAMP recorded_utc "%Y-%m-%dT%H:%M:%SZ" UTC)
cmake_host_system_information(RESULT processor_name QUERY PROCESSOR_NAME)
cmake_host_system_information(RESULT os_name QUERY OS_NAME)
cmake_host_system_information(RESULT os_release QUERY OS_RELEASE)
file(SHA256 "${BENCHMARK_EXECUTABLE}" executable_sha256)
file(WRITE "${info_file}"
    "recorded_utc=${recorded_utc}\n"
    "started_utc=${started_utc}\n"
    "build_config=${BENCHMARK_CONFIG}\n"
    "events=${BENCHMARK_EVENTS}\n"
    "trials=${BENCHMARK_TRIALS}\n"
    "compiler=${BENCHMARK_COMPILER}\n"
    "compiler_id=${BENCHMARK_COMPILER_ID}\n"
    "compiler_version=${BENCHMARK_COMPILER_VERSION}\n"
    "cxx_flags=${BENCHMARK_CXX_FLAGS}\n"
    "cxx_flags_release=${BENCHMARK_CXX_FLAGS_RELEASE}\n"
    "os=${os_name}\n"
    "os_release=${os_release}\n"
    "processor=${processor_name}\n"
    "executable_sha256=${executable_sha256}\n"
)
if(DEFINED BENCHMARK_SERIES_ID)
    file(APPEND "${info_file}" "series_id=${BENCHMARK_SERIES_ID}\n")
endif()
if(DEFINED BENCHMARK_RUN_INDEX)
    file(APPEND "${info_file}" "run_index=${BENCHMARK_RUN_INDEX}\n")
endif()

if(NOT benchmark_stderr STREQUAL "")
    message(WARNING "Benchmark diagnostics:\n${benchmark_stderr}")
endif()
message(STATUS "Benchmark CSV: ${csv_file}")
message(STATUS "Run metadata:  ${info_file}")
