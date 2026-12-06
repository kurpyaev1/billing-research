#include "cpu_research/layout.hpp"

#include <cstddef>
#include <stdexcept>

namespace cpu_research {

SoAInputs make_soa(std::span<const TariffInput> inputs) {
    SoAInputs columns;
    columns.quantities.resize(inputs.size());
    columns.unit_prices_minor.resize(inputs.size());
    columns.fixed_fees_minor.resize(inputs.size());

    for (std::size_t i = 0; i < inputs.size(); ++i) {
        columns.quantities[i] = inputs[i].quantity;
        columns.unit_prices_minor[i] = inputs[i].unit_price_minor;
        columns.fixed_fees_minor[i] = inputs[i].fixed_fee_minor;
    }
    return columns;
}

void calculate_aos(std::span<const TariffInput> inputs,
                   std::span<std::int64_t> output) {
    if (output.size() != inputs.size()) {
        throw std::invalid_argument("AoS output length differs from input length");
    }

    for (std::size_t i = 0; i < inputs.size(); ++i) {
        output[i] = calculate_charge(inputs[i]);
    }
}

void calculate_soa(const SoAInputs& inputs,
                   std::span<std::int64_t> output) {
    const auto count = inputs.quantities.size();
    if (inputs.unit_prices_minor.size() != count ||
        inputs.fixed_fees_minor.size() != count ||
        output.size() != count) {
        throw std::invalid_argument("SoA column and output lengths differ");
    }

    for (std::size_t i = 0; i < count; ++i) {
        const TariffInput input{
            inputs.quantities[i],
            inputs.unit_prices_minor[i],
            inputs.fixed_fees_minor[i]
        };
        output[i] = calculate_charge(input);
    }
}

}  // namespace cpu_research
