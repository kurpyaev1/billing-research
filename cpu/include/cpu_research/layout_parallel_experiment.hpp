#ifndef CPU_RESEARCH_LAYOUT_PARALLEL_EXPERIMENT_HPP
#define CPU_RESEARCH_LAYOUT_PARALLEL_EXPERIMENT_HPP

#include "cpu_research/layout_simd_experiment.hpp"

#include <cstddef>
#include <cstdint>
#include <span>
#include <vector>

namespace cpu_research::experimental {

// Diagnostic-only executor for CP-1, not a shared billing API.
// Outputs for successful computations match the stage 13.1 algorithms.
// On an error the earliest failing input determines the exception, but
// concurrently written output positions after that input are unspecified.
enum class ParallelLayout { aos, soa };
enum class ParallelKernel { scalar_opt, simd };

struct WorkRange {
    std::size_t begin{};
    std::size_t end{};
};

// Disjoint, ordered ranges covering [0, count). Except for the last range,
// boundaries are multiples of 8 int64 output elements. The benchmark
// allocates the output base at 64-byte alignment to avoid false sharing.
[[nodiscard]] std::vector<WorkRange> split_aligned_ranges(std::size_t count,
                                                           std::size_t workers);

// Evaluate a single disjoint range, using no copying of SoA columns.
// Caller supplies matching AoS/SoA data and output lengths.
void calculate_parallel_range(std::span<const TariffInput> aos,
                              const SoAInputs& soa,
                              std::span<std::int64_t> output,
                              ParallelLayout layout,
                              ParallelKernel kernel,
                              WorkRange range);

struct ParallelMeasurement {
    std::int64_t elapsed_ns{};
    std::size_t worker_count{};
    bool affinity_verified{};
};

// Spawns worker threads and warms each worker's own range before timing.
// Thread creation, input preparation, affinity setup, and prewarm are excluded.
// The timed region includes start/finish barrier costs and repeated processing.
// With pin_threads=true, each worker is pinned to one logical CPU and verified.
[[nodiscard]] ParallelMeasurement measure_parallel(
    std::span<const TariffInput> aos,
    const SoAInputs& soa,
    std::span<std::int64_t> output,
    ParallelLayout layout,
    ParallelKernel kernel,
    std::span<const int> logical_cpus,
    std::size_t passes,
    bool pin_threads = true);

} // namespace cpu_research::experimental

#endif
