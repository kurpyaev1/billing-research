#ifndef CPU_RESEARCH_LAYOUT_HPP
#define CPU_RESEARCH_LAYOUT_HPP

#include "cpu_research/tariff.hpp"

#include <cstdint>
#include <span>
#include <vector>

namespace cpu_research {

// Diagnostic SoA layout, local to CP-1. Not a shared billing API.
struct SoAInputs {
    std::vector<std::int64_t> quantities;
    std::vector<std::int64_t> unit_prices_minor;
    std::vector<std::int64_t> fixed_fees_minor;
};

// Converts AoS to SoA. Construction and allocations must stay outside benchmarks.
[[nodiscard]] SoAInputs make_soa(std::span<const TariffInput> inputs);

// Output size must match input size. Inputs and output must not overlap.
// Processing is sequential: on an error the prefix may already be written.
// Every event uses the existing calculate_charge() and its error semantics.
void calculate_aos(std::span<const TariffInput> inputs,
                   std::span<std::int64_t> output);

// All three input columns and output must have identical lengths.
void calculate_soa(const SoAInputs& inputs,
                   std::span<std::int64_t> output);

}  // namespace cpu_research

#endif
