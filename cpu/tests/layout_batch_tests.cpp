#include "cpu_research/layout_batch.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
using cpu_research::calculate_charge;
using cpu_research::make_soa;
using cpu_research::experimental::calculate_aos_per_operation;
using cpu_research::experimental::calculate_soa_per_operation;
using cpu_research::experimental::calculate_aos_batched;
using cpu_research::experimental::calculate_soa_batched;

constexpr auto maximum = std::numeric_limits<std::int64_t>::max();
std::vector<TariffInput> sample() {
    return {{3, 12500, 500}, {0, 100, 80}, {7, 0, 25},
            {2, 125, 0}, {0, 0, 0}, {1, 150, 6}, {9, 3, 20}};
}
std::vector<std::int64_t> expected(std::span<const TariffInput> rows) {
    std::vector<std::int64_t> output;
    for (const auto& row : rows) output.push_back(calculate_charge(row));
    return output;
}
} // namespace

TEST(LayoutBatch, EmptyAoS) {
    const std::vector<TariffInput> rows;
    std::vector<std::int64_t> output;
    EXPECT_NO_THROW(calculate_aos_per_operation(rows, output));
    EXPECT_NO_THROW(calculate_aos_batched(rows, output, 1));
    EXPECT_NO_THROW(calculate_aos_batched(rows, output, 1024));
}
TEST(LayoutBatch, EmptySoA) {
    const auto columns = make_soa(std::vector<TariffInput>{});
    std::vector<std::int64_t> output;
    EXPECT_NO_THROW(calculate_soa_per_operation(columns, output));
    EXPECT_NO_THROW(calculate_soa_batched(columns, output, 1));
    EXPECT_NO_THROW(calculate_soa_batched(columns, output, 1024));
}
TEST(LayoutBatch, ExpectedAoS) {
    const auto rows = sample();
    const std::vector<std::int64_t> reference{38000, 80, 25, 250, 0, 156, 47};
    std::vector<std::int64_t> output(rows.size());
    calculate_aos_per_operation(rows, output);
    EXPECT_EQ(output, reference);
    calculate_aos_batched(rows, output, 3);
    EXPECT_EQ(output, reference);
}
TEST(LayoutBatch, ExpectedSoA) {
    const auto rows = sample();
    const auto columns = make_soa(rows);
    const auto reference = expected(rows);
    std::vector<std::int64_t> output(rows.size());
    calculate_soa_per_operation(columns, output);
    EXPECT_EQ(output, reference);
    calculate_soa_batched(columns, output, 3);
    EXPECT_EQ(output, reference);
}
TEST(LayoutBatch, BatchSizeOneBothLayouts) {
    const auto rows = sample();
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> aos(rows.size()), soa(rows.size());
    calculate_aos_batched(rows, aos, 1);
    calculate_soa_batched(columns, soa, 1);
    EXPECT_EQ(aos, soa);
    EXPECT_EQ(aos, expected(rows));
}
TEST(LayoutBatch, BatchLongerThanInput) {
    const auto rows = sample();
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> aos(rows.size()), soa(rows.size());
    calculate_aos_batched(rows, aos, 16384);
    calculate_soa_batched(columns, soa, 16384);
    EXPECT_EQ(aos, expected(rows));
    EXPECT_EQ(aos, soa);
}
TEST(LayoutBatch, NonMultipleTailAndMultipleBatches) {
    std::vector<TariffInput> rows;
    for (int i = 0; i < 29; ++i) rows.push_back({i, i * 5 + 2, i % 4});
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> aos(rows.size()), soa(rows.size());
    for (const std::size_t batch : {std::size_t{2}, std::size_t{7}, std::size_t{16}}) {
        std::fill(aos.begin(), aos.end(), -999);
        std::fill(soa.begin(), soa.end(), -999);
        calculate_aos_batched(rows, aos, batch);
        calculate_soa_batched(columns, soa, batch);
        EXPECT_EQ(aos, expected(rows));
        EXPECT_EQ(aos, soa);
    }
}
TEST(LayoutBatch, ZeroBatchRejectedForBothLayouts) {
    const auto rows = sample();
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> output(rows.size(), -999);
    EXPECT_THROW(calculate_aos_batched(rows, output, 0), std::invalid_argument);
    EXPECT_THROW(calculate_soa_batched(columns, output, 0), std::invalid_argument);
    EXPECT_TRUE(std::all_of(output.begin(), output.end(), [](auto value) { return value == -999; }));
}
TEST(LayoutBatch, AoSOutputMismatchRejectedBeforeWriting) {
    const auto rows = sample();
    std::vector<std::int64_t> output(rows.size() - 1, -999);
    EXPECT_THROW(calculate_aos_per_operation(rows, output), std::invalid_argument);
    EXPECT_THROW(calculate_aos_batched(rows, output, 2), std::invalid_argument);
    EXPECT_TRUE(std::all_of(output.begin(), output.end(), [](auto value) { return value == -999; }));
}
TEST(LayoutBatch, SoAColumnMismatchRejectedBeforeWriting) {
    const auto rows = sample();
    auto columns = make_soa(rows);
    columns.unit_prices_minor.pop_back();
    std::vector<std::int64_t> output(rows.size(), -999);
    EXPECT_THROW(calculate_soa_per_operation(columns, output), std::invalid_argument);
    EXPECT_THROW(calculate_soa_batched(columns, output, 2), std::invalid_argument);
    EXPECT_TRUE(std::all_of(output.begin(), output.end(), [](auto value) { return value == -999; }));
}
TEST(LayoutBatch, SoAOutputMismatchRejectedBeforeWriting) {
    const auto columns = make_soa(sample());
    std::vector<std::int64_t> output(columns.quantities.size() - 1, -999);
    EXPECT_THROW(calculate_soa_per_operation(columns, output), std::invalid_argument);
    EXPECT_THROW(calculate_soa_batched(columns, output, 2), std::invalid_argument);
    EXPECT_TRUE(std::all_of(output.begin(), output.end(), [](auto value) { return value == -999; }));
}
TEST(LayoutBatch, NonnegativeBoundaries) {
    const std::vector<TariffInput> rows{
        {0, maximum, maximum}, {1, maximum, 0}, {maximum, 1, 0},
        {2, maximum / 2, 1}, {0, 0, 0}, {1, 0, maximum}};
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> aos(rows.size()), soa(rows.size());
    calculate_aos_per_operation(rows, aos);
    calculate_soa_per_operation(columns, soa);
    EXPECT_EQ(aos, expected(rows));
    EXPECT_EQ(aos, soa);
    calculate_aos_batched(rows, aos, 4);
    calculate_soa_batched(columns, soa, 4);
    EXPECT_EQ(aos, expected(rows));
    EXPECT_EQ(aos, soa);
}
TEST(LayoutBatch, RejectsNegativeValues) {
    for (const TariffInput row : std::vector<TariffInput>{{-1, 1, 1}, {1, -1, 1}, {1, 1, -1}}) {
        const std::vector<TariffInput> rows{row};
        const auto columns = make_soa(rows);
        std::vector<std::int64_t> output(1);
        EXPECT_THROW(calculate_aos_per_operation(rows, output), std::invalid_argument);
        EXPECT_THROW(calculate_soa_per_operation(columns, output), std::invalid_argument);
        EXPECT_THROW(calculate_aos_batched(rows, output, 16), std::invalid_argument);
        EXPECT_THROW(calculate_soa_batched(columns, output, 16), std::invalid_argument);
    }
}
TEST(LayoutBatch, RejectsMultiplicationOverflow) {
    const std::vector<TariffInput> rows{{maximum, 2, 0}};
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> output(1);
    EXPECT_THROW(calculate_aos_per_operation(rows, output), std::overflow_error);
    EXPECT_THROW(calculate_soa_per_operation(columns, output), std::overflow_error);
    EXPECT_THROW(calculate_aos_batched(rows, output, 7), std::overflow_error);
    EXPECT_THROW(calculate_soa_batched(columns, output, 7), std::overflow_error);
}
TEST(LayoutBatch, RejectsAdditionOverflow) {
    const std::vector<TariffInput> rows{{1, maximum, 1}};
    const auto columns = make_soa(rows);
    std::vector<std::int64_t> output(1);
    EXPECT_THROW(calculate_aos_per_operation(rows, output), std::overflow_error);
    EXPECT_THROW(calculate_soa_per_operation(columns, output), std::overflow_error);
    EXPECT_THROW(calculate_aos_batched(rows, output, 16), std::overflow_error);
    EXPECT_THROW(calculate_soa_batched(columns, output, 16), std::overflow_error);
}
TEST(LayoutBatch, PrefixMayBeWrittenOnInvalidEvent) {
    const std::vector<TariffInput> rows{{1, 2, 3}, {1, -1, 0}, {1, 1, 0}};
    std::vector<std::int64_t> output(rows.size(), -999);
    EXPECT_THROW(calculate_aos_batched(rows, output, 2), std::invalid_argument);
    EXPECT_EQ(output[0], 5);
    EXPECT_EQ(output[2], -999);
}
