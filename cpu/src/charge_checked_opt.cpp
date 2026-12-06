#include "cpu_research/layout_simd_experiment.hpp"

#include <stdexcept>

namespace cpu_research::experimental {
namespace {

// Invalid inputs are rare and are not part of performance measurements.
// On failure, delegate to the existing reference function. This preserves
// the exact exception type/message even when its wording differs between
// project revisions. No reference call occurs on the successful hot path.
[[noreturn]] void throw_reference_error(std::int64_t quantity,
                                        std::int64_t unit_price_minor,
                                        std::int64_t fixed_fee_minor) {
    (void)cpu_research::calculate_charge(
        TariffInput{quantity, unit_price_minor, fixed_fee_minor});
    // Fail explicitly if the optimized check disagrees with the reference.
    throw std::logic_error("Stage 13.1: optimized/reference error decision mismatch");
}

} // namespace

// In a separate translation unit: without LTO, the scalar call is not inlined.
// Only the overflow checks change; exceptional behavior follows the reference.
std::int64_t calculate_charge_checked_opt(std::int64_t quantity,
                                          std::int64_t unit_price_minor,
                                          std::int64_t fixed_fee_minor) {
    if (quantity < 0 || unit_price_minor < 0 || fixed_fee_minor < 0) {
        throw_reference_error(quantity, unit_price_minor, fixed_fee_minor);
    }

    std::int64_t product{};
    if (__builtin_mul_overflow(quantity, unit_price_minor, &product)) {
        throw_reference_error(quantity, unit_price_minor, fixed_fee_minor);
    }

    std::int64_t result{};
    if (__builtin_add_overflow(product, fixed_fee_minor, &result)) {
        throw_reference_error(quantity, unit_price_minor, fixed_fee_minor);
    }
    return result;
}

} // namespace cpu_research::experimental
