#include "cpu_research/tariff.hpp"

#include <limits>
#include <stdexcept>

using namespace std;

namespace cpu_research {

std::int64_t calculate_charge(const TariffInput& input) {
    const auto& [quantity, price, fee] = input;
    constexpr auto max = std::numeric_limits<std::int64_t>::max();

    if (quantity < 0 || price < 0 || fee < 0) {
        throw std::invalid_argument("Negative tariff input");
    }

    if (quantity && price > max / quantity) {
        throw std::overflow_error("Multiplication overflow");
    }

    const auto amount = quantity * price;

    if (amount > max - fee) {
        throw std::overflow_error("Addition overflow");
    }

    return amount + fee;
}

} // namespace cpu_research
