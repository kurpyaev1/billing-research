#include "cpu_research/layout_call_experiment.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
using cpu_research::make_soa;
using cpu_research::calculate_charge;
using cpu_research::calculate_aos;
using cpu_research::calculate_soa;
using cpu_research::experimental::calculate_charge_fields;
using cpu_research::experimental::calculate_aos_fields;
using cpu_research::experimental::calculate_soa_fields;

constexpr auto max_value = std::numeric_limits<std::int64_t>::max();
constexpr std::int64_t untouched = -999;

std::vector<TariffInput> sample() {
    return {{3, 12500, 500}, {0, 100, 80}, {7, 0, 25}, {2, 125, 0}, {0, 0, 0}};
}
}  // namespace

TEST(LayoutCallExperiment, EmptyInputs) {
    const std::vector<TariffInput> inputs;
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> output;
    EXPECT_NO_THROW(calculate_aos_fields(inputs, output));
    EXPECT_NO_THROW(calculate_soa_fields(columns, output));
}

TEST(LayoutCallExperiment, IndependentExpectedResults) {
    const auto inputs = sample();
    const auto columns = make_soa(inputs);
    const std::vector<std::int64_t> expected{38000, 80, 25, 250, 0};
    std::vector<std::int64_t> aos(inputs.size());
    std::vector<std::int64_t> soa(inputs.size());
    calculate_aos_fields(inputs, aos);
    calculate_soa_fields(columns, soa);
    EXPECT_EQ(aos, expected);
    EXPECT_EQ(soa, expected);
}

TEST(LayoutCallExperiment, FieldsMatchReferenceOnBoundaries) {
    const std::vector<TariffInput> boundaries{
        {0, max_value, max_value},
        {1, max_value, 0},
        {max_value, 1, 0},
        {2, max_value / 2, 1},
        {1, 0, max_value},
        {0, 0, 0}
    };
    for (const auto& input : boundaries) {
        EXPECT_EQ(calculate_charge_fields(input.quantity, input.unit_price_minor,
                                          input.fixed_fee_minor), calculate_charge(input));
    }
}

TEST(LayoutCallExperiment, RejectsNegativeValuesWithSameException) {
    for (const auto& input : std::vector<TariffInput>{{-1, 0, 0}, {0, -1, 0}, {0, 0, -1}}) {
        EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
        EXPECT_THROW(static_cast<void>(calculate_charge_fields(
                         input.quantity, input.unit_price_minor, input.fixed_fee_minor)),
                     std::invalid_argument);
    }
}

TEST(LayoutCallExperiment, RejectsMultiplicationOverflow) {
    const TariffInput input{max_value, 2, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
    EXPECT_THROW(static_cast<void>(calculate_charge_fields(
                     input.quantity, input.unit_price_minor, input.fixed_fee_minor)),
                 std::overflow_error);
}

TEST(LayoutCallExperiment, RejectsAdditionOverflow) {
    const TariffInput input{1, max_value, 1};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
    EXPECT_THROW(static_cast<void>(calculate_charge_fields(
                     input.quantity, input.unit_price_minor, input.fixed_fee_minor)),
                 std::overflow_error);
}

TEST(LayoutCallExperiment, RejectsShortAoSOutput) {
    const auto inputs = sample();
    std::vector<std::int64_t> output(inputs.size() - 1);
    EXPECT_THROW(calculate_aos_fields(inputs, output), std::invalid_argument);
}

TEST(LayoutCallExperiment, RejectsMisalignedSoAColumns) {
    auto columns = make_soa(sample());
    columns.fixed_fees_minor.pop_back();
    std::vector<std::int64_t> output(columns.quantities.size());
    EXPECT_THROW(calculate_soa_fields(columns, output), std::invalid_argument);
}

TEST(LayoutCallExperiment, RejectsShortSoAOutput) {
    const auto columns = make_soa(sample());
    std::vector<std::int64_t> output(columns.quantities.size() - 1);
    EXPECT_THROW(calculate_soa_fields(columns, output), std::invalid_argument);
}

TEST(LayoutCallExperiment, FailingSecondElementPreservesPrefix) {
    const std::vector<TariffInput> inputs{{2, 100, 5}, {-1, 100, 5}, {3, 100, 5}};
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos(inputs.size(), untouched);
    std::vector<std::int64_t> soa(inputs.size(), untouched);
    EXPECT_THROW(calculate_aos_fields(inputs, aos), std::invalid_argument);
    EXPECT_THROW(calculate_soa_fields(columns, soa), std::invalid_argument);
    const std::vector<std::int64_t> expected{205, untouched, untouched};
    EXPECT_EQ(aos, expected);
    EXPECT_EQ(soa, expected);
}

TEST(LayoutCallExperiment, Deterministic4096MatchBothReferenceExecutors) {
    std::vector<TariffInput> inputs;
    inputs.reserve(4096);
    for (std::size_t i = 0; i < 4096; ++i) {
        inputs.push_back({static_cast<std::int64_t>(i % 23),
                          static_cast<std::int64_t>(50 + (i * 17) % 10000),
                          static_cast<std::int64_t>((i % 11) * 13)});
    }
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> aos_reference(inputs.size());
    std::vector<std::int64_t> soa_reference(inputs.size());
    std::vector<std::int64_t> aos_fields(inputs.size());
    std::vector<std::int64_t> soa_fields(inputs.size());
    calculate_aos(inputs, aos_reference);
    calculate_soa(columns, soa_reference);
    calculate_aos_fields(inputs, aos_fields);
    calculate_soa_fields(columns, soa_fields);
    EXPECT_EQ(soa_reference, aos_reference);
    EXPECT_EQ(aos_fields, aos_reference);
    EXPECT_EQ(soa_fields, aos_reference);
}

TEST(LayoutCallExperiment, InputsArePreserved) {
    const auto inputs = sample();
    const auto unchanged = inputs;
    const auto columns = make_soa(inputs);
    std::vector<std::int64_t> output(inputs.size());
    calculate_aos_fields(inputs, output);
    calculate_soa_fields(columns, output);
    for (std::size_t i = 0; i < inputs.size(); ++i) {
        EXPECT_EQ(inputs[i].quantity, unchanged[i].quantity);
        EXPECT_EQ(inputs[i].unit_price_minor, unchanged[i].unit_price_minor);
        EXPECT_EQ(inputs[i].fixed_fee_minor, unchanged[i].fixed_fee_minor);
    }
}
