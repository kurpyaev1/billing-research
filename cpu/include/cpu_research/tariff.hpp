#ifndef CPU_RESEARCH_TARIFF_HPP
#define CPU_RESEARCH_TARIFF_HPP

#include <cstdint>

using std::int64_t;

namespace cpu_research {

struct TariffInput {
    int64_t quantity{};
    int64_t unit_price_minor{};
    int64_t fixed_fee_minor{};
};

// Local diagnostic contract, not the shared billing API.
// All inputs must be nonnegative.
// The fixed fee is charged even when quantity is zero.
// Throws std::invalid_argument for negative inputs.
// Throws std::overflow_error if the result cannot fit in int64_t.
[[nodiscard]] int64_t calculate_charge(const TariffInput& input);

}  // namespace cpu_research

#endif
