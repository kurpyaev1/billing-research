# Four dataset sizes, 3 independent benchmark processes per size.
# Each child process runs 7 paired AoS/SoA trials.

if(NOT BENCHMARK_CONFIG STREQUAL "Release")
    message(FATAL_ERROR "Matrix requires Release, got '${BENCHMARK_CONFIG}'.")
endif()
if(NOT DEFINED BENCHMARK_EXECUTABLE OR
   NOT EXISTS "${BENCHMARK_EXECUTABLE}")
    message(FATAL_ERROR "Benchmark executable not found: ${BENCHMARK_EXECUTABLE}")
endif()
if(NOT DEFINED BENCHMARK_RESULTS_DIR OR
   BENCHMARK_RESULTS_DIR STREQUAL "")
    message(FATAL_ERROR "BENCHMARK_RESULTS_DIR was not specified")
endif()

set(sizes 10000 100000 1000000 10000000)
set(independent_runs 3)
set(trials_per_run 7)

file(MAKE_DIRECTORY "${BENCHMARK_RESULTS_DIR}")
# A matrix and single-run benchmark must not compete for CPU within this project.
file(LOCK "${BENCHMARK_RESULTS_DIR}/.layout-benchmark.lock"
    GUARD PROCESS TIMEOUT 0 RESULT_VARIABLE lock_result)
if(NOT lock_result STREQUAL "0")
    message(FATAL_ERROR "Another layout experiment is running: ${lock_result}")
endif()

string(TIMESTAMP stamp "%Y%m%d-%H%M%S" UTC)
set(series_id "matrix-${stamp}")
set(series_dir "${BENCHMARK_RESULTS_DIR}/${series_id}")
set(suffix 1)
while(EXISTS "${series_dir}")
    set(series_id "matrix-${stamp}-${suffix}")
    set(series_dir "${BENCHMARK_RESULTS_DIR}/${series_id}")
    math(EXPR suffix "${suffix} + 1")
endwhile()
file(MAKE_DIRECTORY "${series_dir}")
string(TIMESTAMP started_utc "%Y-%m-%dT%H:%M:%SZ" UTC)
string(JOIN "," sizes_csv ${sizes})
set(manifest "${series_dir}/manifest.txt")
set(manifest_body
    "series_id=${series_id}\n"
    "started_utc=${started_utc}\n"
    "events=${sizes_csv}\n"
    "runs_per_size=${independent_runs}\n"
    "trials_per_run=${trials_per_run}\n"
    "build_config=${BENCHMARK_CONFIG}\n")
string(CONCAT manifest_body ${manifest_body})
file(WRITE "${manifest}" "${manifest_body}status=incomplete\n")
message(STATUS "Matrix directory: ${series_dir}")

foreach(run_index RANGE 1 ${independent_runs})
    set(round_sizes ${sizes})
    # Alternate dataset-size order to limit systematic warmup/time-order bias.
    math(EXPR even "${run_index} % 2")
    if(even EQUAL 0)
        list(REVERSE round_sizes)
    endif()
    if(run_index LESS 10)
        set(run_label "0${run_index}")
    else()
        set(run_label "${run_index}")
    endif()
    foreach(events IN LISTS round_sizes)
        message(STATUS "Independent run ${run_index}/${independent_runs}: ${events} events")
        execute_process(
            COMMAND "${CMAKE_COMMAND}"
                "-DBENCHMARK_EXECUTABLE=${BENCHMARK_EXECUTABLE}"
                "-DBENCHMARK_CONFIG=${BENCHMARK_CONFIG}"
                "-DBENCHMARK_RESULTS_DIR=${series_dir}"
                "-DBENCHMARK_COMPILER=${BENCHMARK_COMPILER}"
                "-DBENCHMARK_COMPILER_ID=${BENCHMARK_COMPILER_ID}"
                "-DBENCHMARK_COMPILER_VERSION=${BENCHMARK_COMPILER_VERSION}"
                "-DBENCHMARK_CXX_FLAGS=${BENCHMARK_CXX_FLAGS}"
                "-DBENCHMARK_CXX_FLAGS_RELEASE=${BENCHMARK_CXX_FLAGS_RELEASE}"
                "-DBENCHMARK_EVENTS=${events}"
                "-DBENCHMARK_TRIALS=${trials_per_run}"
                "-DBENCHMARK_FILE_STEM=layout-${events}-run${run_label}"
                "-DBENCHMARK_SERIES_ID=${series_id}"
                "-DBENCHMARK_RUN_INDEX=${run_index}"
                -P "${CMAKE_CURRENT_LIST_DIR}/run-layout-benchmark.cmake"
            RESULT_VARIABLE run_status
            OUTPUT_VARIABLE run_stdout
            ERROR_VARIABLE run_stderr
        )
        if(NOT run_status STREQUAL "0")
            message(FATAL_ERROR
                "Matrix stopped at ${events} events, run ${run_index}.\n"
                "Partial files remain in ${series_dir}; status=incomplete.\n"
                "${run_stdout}\n${run_stderr}")
        endif()
    endforeach()
endforeach()

string(TIMESTAMP finished_utc "%Y-%m-%dT%H:%M:%SZ" UTC)
file(WRITE "${manifest}"
    "${manifest_body}finished_utc=${finished_utc}\nstatus=complete\n")
message(STATUS "Matrix completed: ${series_dir}")
message(STATUS "Use Build on analyze_layout_matrix to generate summary.csv")
