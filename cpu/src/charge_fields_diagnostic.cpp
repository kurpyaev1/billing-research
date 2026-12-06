#include "cpu_research/layout_call_experiment.hpp"

#include <limits>
#include <stdexcept>

namespace cpu_research::experimental {

// Deliberate diagnostic duplicate of calculate_charge(), not a new financial rule.
// The production/reference function is unchanged so stage-06/07 binaries remain comparable.
// This function is defined in a different translation unit to avoid ordinary inlining
// without LTO. Check its call site in the actual Release disassembly.
std::int64_t calculate_charge_fields(std::int64_t quantity,
                                     std::int64_t unit_price_minor,
                                     std::int64_t fixed_fee_minor) {
    if (quantity < 0 || unit_price_minor < 0 || fixed_fee_minor < 0) {
        throw std::invalid_argument("Tariff inputs must be nonnegative");
    }

    constexpr auto limit = std::numeric_limits<std::int64_t>::max();
    if (quantity != 0 && unit_price_minor > limit / quantity) {
        throw std::overflow_error("Tariff multiplication overflow");
    }
    const auto variable_charge = quantity * unit_price_minor;
    if (variable_charge > limit - fixed_fee_minor) {
        throw std::overflow_error("Tariff addition overflow");
    }
    return variable_charge + fixed_fee_minor;
}

}  // namespace cpu_research::experimental
