#ifndef CPU_RESEARCH_LAYOUT_BATCH_HPP
#define CPU_RESEARCH_LAYOUT_BATCH_HPP

#include "cpu_research/layout_call_experiment.hpp"

#include <cstddef>
#include <cstdint>
#include <span>

namespace cpu_research::experimental {

// CP-1 diagnostic API only. No pricing, rounding or financial rules are changed.
// Two execution granularities apply exactly the same checked charge_fields formula.
// Both methods require disjoint input and output buffers. On a calculation error,
// an already-computed output prefix may remain, as in the original CP-1 executors.

// Each event crosses a non-inlined per-event dispatch boundary.
void calculate_aos_per_operation(std::span<const TariffInput> inputs,
                                 std::span<std::int64_t> output);
void calculate_soa_per_operation(const SoAInputs& inputs,
                                 std::span<std::int64_t> output);

// Each batch crosses one non-inlined dispatch boundary; calculation inside the batch
// calls the same calculate_charge_fields() as the per-operation executor.
// batch_size must be greater than zero; the final batch may be shorter.
void calculate_aos_batched(std::span<const TariffInput> inputs,
                           std::span<std::int64_t> output,
                           std::size_t batch_size);
void calculate_soa_batched(const SoAInputs& inputs,
                           std::span<std::int64_t> output,
                           std::size_t batch_size);

} // namespace cpu_research::experimental

#endif
