#include "cpu_research/layout_access_branch.hpp"

#include <limits>
#include <numeric>
#include <stdexcept>

namespace cpu_research::experimental {
namespace {

std::uint64_t splitmix64(std::uint64_t& state) {
    state += 0x9E3779B97F4A7C15ULL;
    auto z = state;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

void shuffle_indices(std::vector<std::uint32_t>& indexes, std::uint64_t seed) {
    // Fixed algorithm, reproducible on all supported standard library implementations.
    for (std::size_t i = indexes.size(); i > 1; --i) {
        const auto j = static_cast<std::size_t>(splitmix64(seed) % i);
        const auto tmp = indexes[i - 1];
        indexes[i - 1] = indexes[j];
        indexes[j] = tmp;
    }
}

} // namespace

std::vector<std::uint32_t> make_index_order(std::size_t count,
                                            bool shuffle,
                                            std::uint64_t seed) {
    if (count > static_cast<std::size_t>(std::numeric_limits<std::uint32_t>::max())) {
        throw std::invalid_argument("Index count exceeds uint32_t limit");
    }
    std::vector<std::uint32_t> order(count);
    std::iota(order.begin(), order.end(), std::uint32_t{0});
    if (shuffle) {
        shuffle_indices(order, seed);
    }
    return order;
}

std::vector<TariffInput> make_branch_inputs(std::size_t count,
                                            BranchPattern pattern,
                                            std::uint64_t seed) {
    if ((pattern == BranchPattern::Alternating || pattern == BranchPattern::ShuffledHalf)
        && (count == 0 || count % 2 != 0)) {
        throw std::invalid_argument("Mixed branch distributions require a positive even count");
    }

    std::vector<TariffInput> rows(count);
    for (std::size_t i = 0; i < count; ++i) {
        bool nonzero = false;
        switch (pattern) {
        case BranchPattern::AllZero: nonzero = false; break;
        case BranchPattern::AllNonzero: nonzero = true; break;
        case BranchPattern::Alternating: nonzero = (i % 2 != 0); break;
        case BranchPattern::ShuffledHalf: nonzero = (i >= count / 2); break;
        }
        // Identical nonzero values, tariff and fee for all events. This controls the
        // number of divisions across the two 50/50 branch-distribution cases.
        rows[i] = {nonzero ? 7 : 0, 101, 13};
    }
    if (pattern == BranchPattern::ShuffledHalf) {
        // Shuffle exactly half zeros and half nonzero records without changing
        // the multiset. The shuffle is outside the measurement.
        auto order = make_index_order(count, true, seed);
        std::vector<TariffInput> reordered(count);
        for (std::size_t i = 0; i < count; ++i) {
            reordered[i] = rows[order[i]];
        }
        return reordered;
    }
    return rows;
}

void calculate_aos_indexed(std::span<const TariffInput> inputs,
                           std::span<const std::uint32_t> order,
                           std::span<std::int64_t> output) {
    if (order.size() != inputs.size() || output.size() != inputs.size()) {
        throw std::invalid_argument("Indexed AoS lengths must match");
    }
    for (std::size_t position = 0; position < order.size(); ++position) {
        const auto& input = inputs[order[position]];
        output[position] = calculate_charge_fields(input.quantity,
                                                    input.unit_price_minor,
                                                    input.fixed_fee_minor);
    }
}

void calculate_soa_indexed(const SoAInputs& inputs,
                           std::span<const std::uint32_t> order,
                           std::span<std::int64_t> output) {
    const auto count = inputs.quantities.size();
    if (inputs.unit_prices_minor.size() != count || inputs.fixed_fees_minor.size() != count ||
        order.size() != count || output.size() != count) {
        throw std::invalid_argument("Indexed SoA lengths must match");
    }
    for (std::size_t position = 0; position < order.size(); ++position) {
        const auto index = order[position];
        output[position] = calculate_charge_fields(inputs.quantities[index],
                                                    inputs.unit_prices_minor[index],
                                                    inputs.fixed_fees_minor[index]);
    }
}

} // namespace cpu_research::experimental
