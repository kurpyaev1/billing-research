#include "cpu_research/layout_batch.hpp"

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <stdexcept>

#if defined(__GNUC__) || defined(__clang__)
#define CP1_BATCH_NOINLINE __attribute__((noinline))
#else
#define CP1_BATCH_NOINLINE
#endif

namespace cpu_research::experimental {
namespace {

// The intentionally separate, non-inlined dispatch boundary models submitting one
// event to a calculation interface. No heap allocation, I/O or result hashing.
CP1_BATCH_NOINLINE std::int64_t dispatch_one(std::int64_t quantity,
                                              std::int64_t unit_price_minor,
                                              std::int64_t fixed_fee_minor) {
    return calculate_charge_fields(quantity, unit_price_minor, fixed_fee_minor);
}

CP1_BATCH_NOINLINE void dispatch_aos_batch(std::span<const TariffInput> input,
                                             std::span<std::int64_t> output) {
    for (std::size_t i = 0; i < input.size(); ++i) {
        const auto& row = input[i];
        output[i] = calculate_charge_fields(row.quantity, row.unit_price_minor,
                                            row.fixed_fee_minor);
    }
}

CP1_BATCH_NOINLINE void dispatch_soa_batch(const SoAInputs& input,
                                             std::size_t offset, std::size_t count,
                                             std::span<std::int64_t> output) {
    for (std::size_t i = 0; i < count; ++i) {
        const auto index = offset + i;
        output[i] = calculate_charge_fields(input.quantities[index],
                                            input.unit_prices_minor[index],
                                            input.fixed_fees_minor[index]);
    }
}

void validate_aos(std::span<const TariffInput> inputs,
                  std::span<std::int64_t> output) {
    if (inputs.size() != output.size()) {
        throw std::invalid_argument("AoS input and output lengths differ");
    }
}

std::size_t validate_soa(const SoAInputs& inputs,
                         std::span<std::int64_t> output) {
    const auto count = inputs.quantities.size();
    if (inputs.unit_prices_minor.size() != count ||
        inputs.fixed_fees_minor.size() != count || output.size() != count) {
        throw std::invalid_argument("SoA input column and output lengths differ");
    }
    return count;
}

void validate_batch_size(std::size_t batch_size) {
    if (batch_size == 0) {
        throw std::invalid_argument("Batch size must be positive");
    }
}

} // namespace

void calculate_aos_per_operation(std::span<const TariffInput> inputs,
                                 std::span<std::int64_t> output) {
    validate_aos(inputs, output);
    for (std::size_t i = 0; i < inputs.size(); ++i) {
        const auto& row = inputs[i];
        output[i] = dispatch_one(row.quantity, row.unit_price_minor,
                                 row.fixed_fee_minor);
    }
}

void calculate_soa_per_operation(const SoAInputs& inputs,
                                 std::span<std::int64_t> output) {
    const auto count = validate_soa(inputs, output);
    for (std::size_t i = 0; i < count; ++i) {
        output[i] = dispatch_one(inputs.quantities[i],
                                 inputs.unit_prices_minor[i],
                                 inputs.fixed_fees_minor[i]);
    }
}

void calculate_aos_batched(std::span<const TariffInput> inputs,
                           std::span<std::int64_t> output,
                           std::size_t batch_size) {
    validate_batch_size(batch_size);
    validate_aos(inputs, output);
    for (std::size_t start = 0; start < inputs.size();) {
        const auto length = std::min(batch_size, inputs.size() - start);
        dispatch_aos_batch(inputs.subspan(start, length), output.subspan(start, length));
        start += length;
    }
}

void calculate_soa_batched(const SoAInputs& inputs,
                           std::span<std::int64_t> output,
                           std::size_t batch_size) {
    validate_batch_size(batch_size);
    const auto count = validate_soa(inputs, output);
    for (std::size_t start = 0; start < count;) {
        const auto length = std::min(batch_size, count - start);
        dispatch_soa_batch(inputs, start, length, output.subspan(start, length));
        start += length;
    }
}

} // namespace cpu_research::experimental
