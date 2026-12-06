#ifndef CPU_RESEARCH_LAYOUT_CALL_EXPERIMENT_HPP
#define CPU_RESEARCH_LAYOUT_CALL_EXPERIMENT_HPP

#include "cpu_research/layout.hpp"

#include <cstdint>
#include <span>

namespace cpu_research::experimental {

// Diagnostic CP-1 experiment only. This is not a shared billing API.
// Matches the reference diagnostic rules: nonnegative inputs and checked int64 math.
[[nodiscard]] std::int64_t calculate_charge_fields(std::int64_t quantity,
                                                   std::int64_t unit_price_minor,
                                                   std::int64_t fixed_fee_minor);

// Same AoS layout as calculate_aos, but passes three scalar arguments.
void calculate_aos_fields(std::span<const TariffInput> inputs,
                          std::span<std::int64_t> output);

// Same SoA layout as calculate_soa, but without a temporary TariffInput.
void calculate_soa_fields(const SoAInputs& inputs,
                          std::span<std::int64_t> output);

}  // namespace cpu_research::experimental

#endif
