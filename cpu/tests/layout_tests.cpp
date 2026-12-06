#include "cpu_research/layout.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

namespace {

using cpu_research::TariffInput;
using cpu_research::SoAInputs;
using cpu_research::calculate_aos;
using cpu_research::calculate_soa;
using cpu_research::make_soa;

constexpr std::int64_t marker = -999;
constexpr std::int64_t max_value = std::numeric_limits<std::int64_t>::max();

std::vector<TariffInput> sample() {
    return {
        {3, 12500, 500},  // 38000
        {0, 400, 80},     // 80
        {7, 0, 25},      // 25
        {2, 125, 0},     // 250
        {0, 0, 0}        // 0
    };
}

std::vector<std::int64_t> expected_sample() {
    return {38000, 80, 25, 250, 0};
}

}  // namespace

TEST(LayoutConversion, EmptyInput) {
    const std::vector<TariffInput> inputs;
    const auto columns = make_soa(inputs);
    EXPECT_TRUE(columns.quantities.empty());
    EXPECT_TRUE(columns.unit_prices_minor.empty());
    EXPECT_TRUE(columns.fixed_fees_minor.empty());
}

TEST(LayoutConversion, PreservesColumnsAndOrdering) {
    const auto inputs = sample();
    const auto columns = make_soa(inputs);
    EXPECT_EQ(columns.quantities, (std::vector<std::int64_t>{3, 0, 7, 2, 0}));
    EXPECT_EQ(columns.unit_prices_minor, (std::vector<std::int64_t>{12500, 400, 0, 125, 0}));
    EXPECT_EQ(columns.fixed_fees_minor, (std::vector<std::int64_t>{500, 80, 25, 0, 0}));
}

TEST(LayoutCalculation, EmptyInput) {
    const std::vector<TariffInput> inputs;
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> output;
    EXPECT_NO_THROW(calculate_aos(inputs, output));
    EXPECT_NO_THROW(calculate_soa(columns, output));
}

TEST(LayoutCalculation, AoSMatchesIndependentExpectedValues) {
    const auto inputs = sample();
    std::vector<std::int64_t> output(inputs.size(), marker);
    calculate_aos(inputs, output);
    EXPECT_EQ(output, expected_sample());
}

TEST(LayoutCalculation, SoAMatchesIndependentExpectedValues) {
    const auto columns = make_soa(sample());
    std::vector<std::int64_t> output(columns.quantities.size(), marker);
    calculate_soa(columns, output);
    EXPECT_EQ(output, expected_sample());
}

TEST(LayoutCalculation, LargeDeterministicSet) {
    std::vector<TariffInput> inputs;
    std::vector<std::int64_t> expected;
    constexpr std::size_t count = 4096;
    inputs.reserve(count);
    expected.reserve(count);

    for (std::size_t i = 0; i < count; ++i) {
        const auto q = static_cast<std::int64_t>(i % 23);
        const auto p = static_cast<std::int64_t>(50 + (i * 17) % 10000);
        const auto f = static_cast<std::int64_t>((i % 11) * 13);
        inputs.push_back({q, p, f});
        expected.push_back(q * p + f);  // independently evaluated, bounded fixture
    }

    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos_result(count, marker);
    std::vector<std::int64_t> soa_result(count, marker);
    calculate_aos(inputs, aos_result);
    calculate_soa(columns, soa_result);
    EXPECT_EQ(aos_result, expected);
    EXPECT_EQ(soa_result, expected);
}

TEST(LayoutShape, AoSRejectsTooShortOutputBeforeWriting) {
    const auto inputs = sample();
    std::vector<std::int64_t> output(inputs.size() - 1, marker);
    EXPECT_THROW(calculate_aos(inputs, output), std::invalid_argument);
    EXPECT_EQ(output, (std::vector<std::int64_t>(inputs.size() - 1, marker)));
}

TEST(LayoutShape, AoSRejectsTooLongOutput) {
    const auto inputs = sample();
    std::vector<std::int64_t> output(inputs.size() + 1, marker);
    EXPECT_THROW(calculate_aos(inputs, output), std::invalid_argument);
    EXPECT_EQ(output, (std::vector<std::int64_t>(inputs.size() + 1, marker)));
}

TEST(LayoutShape, SoARejectsTooShortOutput) {
    const auto columns = make_soa(sample());
    std::vector<std::int64_t> output(columns.quantities.size() - 1, marker);
    EXPECT_THROW(calculate_soa(columns, output), std::invalid_argument);
    EXPECT_EQ(output, (std::vector<std::int64_t>(columns.quantities.size() - 1, marker)));
}

TEST(LayoutShape, SoARejectsTooLongOutput) {
    const auto columns = make_soa(sample());
    std::vector<std::int64_t> output(columns.quantities.size() + 1, marker);
    EXPECT_THROW(calculate_soa(columns, output), std::invalid_argument);
    EXPECT_EQ(output, (std::vector<std::int64_t>(columns.quantities.size() + 1, marker)));
}

TEST(LayoutShape, SoARejectsMismatchedColumnsBeforeWriting) {
    auto columns = make_soa(sample());
    columns.fixed_fees_minor.pop_back();
    std::vector<std::int64_t> output(columns.quantities.size(), marker);
    EXPECT_THROW(calculate_soa(columns, output), std::invalid_argument);
    EXPECT_EQ(output, (std::vector<std::int64_t>(columns.quantities.size(), marker)));
}

TEST(LayoutFailure, NegativeSecondEventPreservesSamePrefix) {
    const std::vector<TariffInput> inputs{{2, 100, 5}, {-1, 100, 5}, {3, 100, 5}};
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos_result(inputs.size(), marker);
    std::vector<std::int64_t> soa_result(inputs.size(), marker);
    EXPECT_THROW(calculate_aos(inputs, aos_result), std::invalid_argument);
    EXPECT_THROW(calculate_soa(columns, soa_result), std::invalid_argument);
    EXPECT_EQ(aos_result, (std::vector<std::int64_t>{205, marker, marker}));
    EXPECT_EQ(soa_result, aos_result);
}

TEST(LayoutFailure, MultiplicationOverflowSecondEventPreservesSamePrefix) {
    const std::vector<TariffInput> inputs{{2, 100, 5}, {max_value, 2, 0}, {3, 100, 5}};
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos_result(inputs.size(), marker);
    std::vector<std::int64_t> soa_result(inputs.size(), marker);
    EXPECT_THROW(calculate_aos(inputs, aos_result), std::overflow_error);
    EXPECT_THROW(calculate_soa(columns, soa_result), std::overflow_error);
    EXPECT_EQ(aos_result, (std::vector<std::int64_t>{205, marker, marker}));
    EXPECT_EQ(soa_result, aos_result);
}

TEST(LayoutFailure, AdditionOverflowSecondEventPreservesSamePrefix) {
    const std::vector<TariffInput> inputs{{2, 100, 5}, {1, max_value, 1}, {3, 100, 5}};
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos_result(inputs.size(), marker);
    std::vector<std::int64_t> soa_result(inputs.size(), marker);
    EXPECT_THROW(calculate_aos(inputs, aos_result), std::overflow_error);
    EXPECT_THROW(calculate_soa(columns, soa_result), std::overflow_error);
    EXPECT_EQ(aos_result, (std::vector<std::int64_t>{205, marker, marker}));
    EXPECT_EQ(soa_result, aos_result);
}

TEST(LayoutContract, NeitherExecutionChangesInputs) {
    auto rows = sample();
    const auto expected_rows = sample();
    auto columns = make_soa(rows);
    const auto expected_columns = make_soa(rows);
    std::vector<std::int64_t> output(rows.size(), marker);
    calculate_aos(rows, output);
    calculate_soa(columns, output);

    EXPECT_EQ(rows.size(), expected_rows.size());
    for (std::size_t i = 0; i < rows.size(); ++i) {
        EXPECT_EQ(rows[i].quantity, expected_rows[i].quantity);
        EXPECT_EQ(rows[i].unit_price_minor, expected_rows[i].unit_price_minor);
        EXPECT_EQ(rows[i].fixed_fee_minor, expected_rows[i].fixed_fee_minor);
    }
    EXPECT_EQ(columns.quantities, expected_columns.quantities);
    EXPECT_EQ(columns.unit_prices_minor, expected_columns.unit_prices_minor);
    EXPECT_EQ(columns.fixed_fees_minor, expected_columns.fixed_fees_minor);
}
