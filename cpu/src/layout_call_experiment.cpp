#include "cpu_research/layout_call_experiment.hpp"

#include <cstddef>
#include <stdexcept>

namespace cpu_research::experimental {

void calculate_aos_fields(std::span<const TariffInput> inputs,
                          std::span<std::int64_t> output) {
    if (output.size() != inputs.size()) {
        throw std::invalid_argument("AoS output length differs from input length");
    }
    for (std::size_t i = 0; i < inputs.size(); ++i) {
        const auto& input = inputs[i];
        output[i] = calculate_charge_fields(input.quantity,
                                            input.unit_price_minor,
                                            input.fixed_fee_minor);
    }
}

void calculate_soa_fields(const SoAInputs& inputs,
                          std::span<std::int64_t> output) {
    const auto count = inputs.quantities.size();
    if (inputs.unit_prices_minor.size() != count ||
        inputs.fixed_fees_minor.size() != count ||
        output.size() != count) {
        throw std::invalid_argument("SoA column and output lengths differ");
    }
    for (std::size_t i = 0; i < count; ++i) {
        output[i] = calculate_charge_fields(inputs.quantities[i],
                                            inputs.unit_prices_minor[i],
                                            inputs.fixed_fees_minor[i]);
    }
}

}  // namespace cpu_research::experimental
