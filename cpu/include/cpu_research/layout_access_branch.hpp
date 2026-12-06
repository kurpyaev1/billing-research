#ifndef CPU_RESEARCH_LAYOUT_ACCESS_BRANCH_HPP
#define CPU_RESEARCH_LAYOUT_ACCESS_BRANCH_HPP

#include "cpu_research/layout_call_experiment.hpp"

#include <cstddef>
#include <cstdint>
#include <span>
#include <vector>

namespace cpu_research::experimental {

enum class BranchPattern { AllZero, AllNonzero, Alternating, ShuffledHalf };

// A deterministic Fisher-Yates permutation, independent of library shuffle implementations.
// This experiment limits N to 1,000,000, so 32-bit indices are sufficient.
[[nodiscard]] std::vector<std::uint32_t> make_index_order(std::size_t count,
                                                           bool shuffle,
                                                           std::uint64_t seed);

// Diagnostic branch input distributions. Alternating/ShuffledHalf contain exactly the
// same multiset of three-field inputs; both require an even, nonzero count.
[[nodiscard]] std::vector<TariffInput> make_branch_inputs(std::size_t count,
                                                          BranchPattern pattern,
                                                          std::uint64_t seed);

// Preconditions: each order index is in [0, inputs.size()), and inputs/output do not
// overlap. The caller validates/generated the index array before timed execution.
// A size mismatch throws invalid_argument before any result is written.
void calculate_aos_indexed(std::span<const TariffInput> inputs,
                           std::span<const std::uint32_t> order,
                           std::span<std::int64_t> output);
void calculate_soa_indexed(const SoAInputs& inputs,
                           std::span<const std::uint32_t> order,
                           std::span<std::int64_t> output);

} // namespace cpu_research::experimental

#endif
