#include "cpu_research/layout_access_branch.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <numeric>
#include <span>
#include <stdexcept>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::experimental::BranchPattern;

TEST(LayoutAccessBranch, EmptyOrder) {
    EXPECT_TRUE(cpu_research::experimental::make_index_order(0, true, 123).empty());
}
TEST(LayoutAccessBranch, IdentityOrder) {
    const auto order = cpu_research::experimental::make_index_order(100, false, 42);
    for (std::size_t i = 0; i < order.size(); ++i) EXPECT_EQ(order[i], i);
}
TEST(LayoutAccessBranch, ShuffledOrderIsPermutation) {
    auto order = cpu_research::experimental::make_index_order(1024, true, 42);
    const auto same = cpu_research::experimental::make_index_order(1024, true, 42);
    EXPECT_EQ(order, same);
    EXPECT_NE(order, cpu_research::experimental::make_index_order(1024, false, 42));
    std::sort(order.begin(), order.end());
    for (std::size_t i = 0; i < order.size(); ++i) EXPECT_EQ(order[i], i);
}
TEST(LayoutAccessBranch, AoSIndexingCorrect) {
    const std::array<TariffInput, 4> inputs{{{0, 12, 13}, {1, 21, 14}, {7, 11, 5}, {10, 4, 99}}};
    const auto order = cpu_research::experimental::make_index_order(4, true, 4);
    std::array<std::int64_t, 4> output{};
    cpu_research::experimental::calculate_aos_indexed(inputs, order, output);
    for (std::size_t i = 0; i < inputs.size(); ++i) {
        EXPECT_EQ(output[i], cpu_research::calculate_charge(inputs[order[i]]));
    }
}
TEST(LayoutAccessBranch, SoAIndexingCorrect) {
    const std::vector<TariffInput> inputs{{0, 12, 13}, {1, 21, 14}, {7, 11, 5}, {10, 4, 99}};
    const auto columns = cpu_research::make_soa(inputs);
    const auto order = cpu_research::experimental::make_index_order(4, true, 4);
    std::vector<std::int64_t> output(4);
    cpu_research::experimental::calculate_soa_indexed(columns, order, output);
    for (std::size_t i = 0; i < inputs.size(); ++i) {
        EXPECT_EQ(output[i], cpu_research::calculate_charge(inputs[order[i]]));
    }
}
TEST(LayoutAccessBranch, EmptyIndexExecutors) {
    const std::vector<TariffInput> empty{};
    const auto columns = cpu_research::make_soa(empty);
    std::vector<std::uint32_t> order;
    std::vector<std::int64_t> output;
    EXPECT_NO_THROW(cpu_research::experimental::calculate_aos_indexed(empty, order, output));
    EXPECT_NO_THROW(cpu_research::experimental::calculate_soa_indexed(columns, order, output));
}
TEST(LayoutAccessBranch, AoSLengthMismatch) {
    const std::vector<TariffInput> inputs{{7, 101, 13}};
    const std::vector<std::uint32_t> empty;
    std::vector<std::int64_t> output(1);
    EXPECT_THROW(cpu_research::experimental::calculate_aos_indexed(inputs, empty, output), std::invalid_argument);
}
TEST(LayoutAccessBranch, SoALengthMismatch) {
    const std::vector<TariffInput> inputs{{7, 101, 13}};
    auto columns = cpu_research::make_soa(inputs);
    const std::vector<std::uint32_t> order{0};
    std::vector<std::int64_t> output(1);
    columns.fixed_fees_minor.clear();
    EXPECT_THROW(cpu_research::experimental::calculate_soa_indexed(columns, order, output), std::invalid_argument);
}
TEST(LayoutAccessBranch, NegativeValuePropagation) {
    const std::vector<TariffInput> inputs{{-1, 101, 13}};
    const std::vector<std::uint32_t> order{0};
    std::vector<std::int64_t> output(1);
    EXPECT_THROW(cpu_research::experimental::calculate_aos_indexed(inputs, order, output), std::invalid_argument);
}
TEST(LayoutAccessBranch, OverflowPropagation) {
    const std::vector<TariffInput> inputs{{std::numeric_limits<std::int64_t>::max(), 2, 0}};
    const std::vector<std::uint32_t> order{0};
    std::vector<std::int64_t> output(1);
    EXPECT_THROW(cpu_research::experimental::calculate_aos_indexed(inputs, order, output), std::overflow_error);
}
TEST(LayoutAccessBranch, AlternatingHalf) {
    const auto rows = cpu_research::experimental::make_branch_inputs(100, BranchPattern::Alternating, 17);
    for (std::size_t i = 0; i < rows.size(); ++i) {
        EXPECT_EQ(rows[i].quantity, (i % 2 == 0 ? 0 : 7));
        EXPECT_EQ(rows[i].unit_price_minor, 101);
        EXPECT_EQ(rows[i].fixed_fee_minor, 13);
    }
}
TEST(LayoutAccessBranch, ShuffledHasSameHistogram) {
    const auto rows = cpu_research::experimental::make_branch_inputs(1000, BranchPattern::ShuffledHalf, 17);
    EXPECT_EQ(std::count_if(rows.begin(), rows.end(), [](const auto& r) { return r.quantity == 0; }), 500);
    EXPECT_EQ(std::count_if(rows.begin(), rows.end(), [](const auto& r) { return r.quantity == 7; }), 500);
    const auto again = cpu_research::experimental::make_branch_inputs(1000, BranchPattern::ShuffledHalf, 17);
    for (std::size_t i = 0; i < rows.size(); ++i) {
        EXPECT_EQ(rows[i].quantity, again[i].quantity);
        EXPECT_EQ(rows[i].unit_price_minor, again[i].unit_price_minor);
        EXPECT_EQ(rows[i].fixed_fee_minor, again[i].fixed_fee_minor);
    }
}
TEST(LayoutAccessBranch, MixedBranchCountMustBeEven) {
    EXPECT_THROW(cpu_research::experimental::make_branch_inputs(101, BranchPattern::Alternating, 17), std::invalid_argument);
    EXPECT_THROW(cpu_research::experimental::make_branch_inputs(101, BranchPattern::ShuffledHalf, 17), std::invalid_argument);
}
TEST(LayoutAccessBranch, AllZeroAndNonzero) {
    const auto zeros = cpu_research::experimental::make_branch_inputs(10, BranchPattern::AllZero, 17);
    const auto nonzero = cpu_research::experimental::make_branch_inputs(10, BranchPattern::AllNonzero, 17);
    for (const auto& input : zeros) EXPECT_EQ(cpu_research::calculate_charge(input), 13);
    for (const auto& input : nonzero) EXPECT_EQ(cpu_research::calculate_charge(input), 720);
}
}
