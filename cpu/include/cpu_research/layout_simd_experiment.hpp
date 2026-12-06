#ifndef CPU_RESEARCH_LAYOUT_SIMD_EXPERIMENT_HPP
#define CPU_RESEARCH_LAYOUT_SIMD_EXPERIMENT_HPP

#include "cpu_research/layout.hpp"

#include <cstdint>
#include <span>

namespace cpu_research::experimental {

// Diagnostic CP-1 only. Not a shared billing API.
// Same nonnegative, checked-int64 semantics and error priority as calculate_charge().
// GCC/Clang builtins are intentional: eliminate the reference's integer division.
[[nodiscard]] std::int64_t calculate_charge_checked_opt(std::int64_t quantity,
                                                       std::int64_t unit_price_minor,
                                                       std::int64_t fixed_fee_minor);

// Scalar and explicit 128-bit SSE2 variants. Each writes one output per input.
// On failure, a prefix may be written, but the failing and subsequent elements
// remain untouched (sequential error order). Input and output must not overlap.
void calculate_aos_scalar_opt(std::span<const TariffInput> input,
                              std::span<std::int64_t> output);
void calculate_soa_scalar_opt(const SoAInputs& input,
                              std::span<std::int64_t> output);
void calculate_aos_simd(std::span<const TariffInput> input,
                        std::span<std::int64_t> output);
void calculate_soa_simd(const SoAInputs& input,
                        std::span<std::int64_t> output);

} // namespace cpu_research::experimental

#endif
