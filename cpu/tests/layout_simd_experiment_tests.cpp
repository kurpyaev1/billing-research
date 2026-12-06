#include "cpu_research/layout_simd_experiment.hpp"
#include "cpu_research/layout_call_experiment.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <stdexcept>
#include <string>
#include <typeinfo>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
namespace ex = cpu_research::experimental;
constexpr auto max_value = std::numeric_limits<std::int64_t>::max();
constexpr auto sentinel = std::int64_t{-123};

void compare_all(std::span<const TariffInput> rows) {
    const auto columns = cpu_research::make_soa(rows);
    std::vector<std::int64_t> reference;
    for (const auto& row : rows) reference.push_back(cpu_research::calculate_charge(row));
    std::array<std::vector<std::int64_t>, 6> out;
    for (auto& result : out) result.resize(rows.size());
    ex::calculate_aos_fields(rows, out[0]);
    ex::calculate_soa_fields(columns, out[1]);
    ex::calculate_aos_scalar_opt(rows, out[2]);
    ex::calculate_soa_scalar_opt(columns, out[3]);
    ex::calculate_aos_simd(rows, out[4]);
    ex::calculate_soa_simd(columns, out[5]);
    for (const auto& result : out) EXPECT_EQ(result, reference);
}

std::vector<TariffInput> sample(std::size_t count) {
    std::vector<TariffInput> values;
    values.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
        values.push_back({static_cast<std::int64_t>(i % 23),
                          static_cast<std::int64_t>((i * 17) % 10000),
                          static_cast<std::int64_t>((i % 11) * 13)});
    }
    return values;
}

void check_failure(const std::vector<TariffInput>& rows, std::size_t prefix) {
    ASSERT_LT(prefix, rows.size());
    const auto soa = cpu_research::make_soa(rows);

    // Obtain the expected exception from the real reference implementation.
    // Do not assume its diagnostic strings match a copied project revision.
    std::string expected_message;
    const std::type_info* expected_type = nullptr;
    try {
        (void)cpu_research::calculate_charge(rows[prefix]);
    } catch (const std::exception& error) {
        expected_message = error.what();
        expected_type = &typeid(error);
    }
    ASSERT_NE(expected_type, nullptr) << "Invalid fixture does not fail in reference";

    for (int mode = 0; mode < 4; ++mode) {
        std::vector<std::int64_t> out(rows.size(), sentinel);
        bool caught = false;
        try {
            switch (mode) {
            case 0: ex::calculate_aos_scalar_opt(rows, out); break;
            case 1: ex::calculate_soa_scalar_opt(soa, out); break;
            case 2: ex::calculate_aos_simd(rows, out); break;
            case 3: ex::calculate_soa_simd(soa, out); break;
            }
        } catch (const std::exception& error) {
            caught = true;
            EXPECT_EQ(expected_message, error.what()) << "mode=" << mode;
            EXPECT_TRUE(typeid(error) == *expected_type) << "mode=" << mode;
        }
        EXPECT_TRUE(caught) << "Expected exception in mode " << mode;
        for (std::size_t i = 0; i < rows.size(); ++i) {
            if (i < prefix) EXPECT_EQ(out[i], cpu_research::calculate_charge(rows[i]));
            else EXPECT_EQ(out[i], sentinel);
        }
    }
}
} // namespace

TEST(LayoutSimdExperiment, EmptyInputs) {
    compare_all({});
}

TEST(LayoutSimdExperiment, SingleInputTail) {
    compare_all(std::vector<TariffInput>{{9, 41, 5}});
}

TEST(LayoutSimdExperiment, EvenSize) {
    compare_all(sample(256));
}

TEST(LayoutSimdExperiment, OddSize) {
    compare_all(sample(257));
}

TEST(LayoutSimdExperiment, LargerFastPath) {
    compare_all(sample(16385));
}

TEST(LayoutSimdExperiment, FullRangeValid) {
    const std::vector<TariffInput> rows{{0, max_value, max_value},
                                        {1, max_value, 0},
                                        {max_value, 1, 0},
                                        {2, max_value / 2, 1},
                                        {1, 0, max_value},
                                        {2'147'483'648, 2, 0},
                                        {3, 2'147'483'648, 0}};
    compare_all(rows);
}

TEST(LayoutSimdExperiment, MaxFastFactor) {
    compare_all(std::vector<TariffInput>{{2'147'483'647, 2'147'483'647, 0},
                                         {2'147'483'647, 2'147'483'647, 1},
                                         {2'147'483'647, 1, max_value / 2}});
}

TEST(LayoutSimdExperiment, OptimizedScalarMatchesReference) {
    for (const auto& row : sample(2048)) {
        EXPECT_EQ(ex::calculate_charge_checked_opt(row.quantity, row.unit_price_minor,
                                                   row.fixed_fee_minor),
                  cpu_research::calculate_charge(row));
    }
}

TEST(LayoutSimdExperiment, NegativeFirstOfPair) {
    check_failure({{-1, 2, 3}, {1, 2, 3}}, 0);
}

TEST(LayoutSimdExperiment, NegativeSecondOfPair) {
    check_failure({{1, 2, 3}, {1, -2, 3}, {1, 2, 3}}, 1);
}

TEST(LayoutSimdExperiment, NegativeFeeFirstOfPair) {
    check_failure({{1, 2, -3}, {1, 2, 3}}, 0);
}

TEST(LayoutSimdExperiment, MultiplicationOverflowSecondOfPair) {
    check_failure({{1, 2, 3}, {max_value, 2, 0}, {1, 2, 3}}, 1);
}

TEST(LayoutSimdExperiment, AdditionOverflowFirstOfPair) {
    check_failure({{1, max_value, 1}, {1, 2, 3}}, 0);
}

TEST(LayoutSimdExperiment, SimdOverflowSecondOfPair) {
    check_failure({{2, 3, 4}, {2'147'483'647, 2'147'483'647, max_value},
                   {2, 3, 4}}, 1);
}

TEST(LayoutSimdExperiment, EarlierErrorWinsInPair) {
    check_failure({{max_value, 2, 0}, {-1, 2, 3}, {1, 2, 3}}, 0);
}

TEST(LayoutSimdExperiment, OutputMismatch) {
    const auto rows = sample(10);
    const auto soa = cpu_research::make_soa(rows);
    std::vector<std::int64_t> out(rows.size() - 1);
    EXPECT_THROW(ex::calculate_aos_scalar_opt(rows, out), std::invalid_argument);
    EXPECT_THROW(ex::calculate_aos_simd(rows, out), std::invalid_argument);
    EXPECT_THROW(ex::calculate_soa_scalar_opt(soa, out), std::invalid_argument);
    EXPECT_THROW(ex::calculate_soa_simd(soa, out), std::invalid_argument);
}

TEST(LayoutSimdExperiment, MismatchedSoAColumns) {
    auto soa = cpu_research::make_soa(sample(10));
    soa.quantities.pop_back();
    std::vector<std::int64_t> out(10);
    EXPECT_THROW(ex::calculate_soa_scalar_opt(soa, out), std::invalid_argument);
    EXPECT_THROW(ex::calculate_soa_simd(soa, out), std::invalid_argument);
}

TEST(LayoutSimdExperiment, InputsAreUnchanged) {
    auto rows = sample(1024);
    const auto saved = rows;
    auto soa = cpu_research::make_soa(rows);
    const auto soa_copy = soa;
    std::vector<std::int64_t> out(rows.size());
    ex::calculate_aos_simd(rows, out);
    ex::calculate_soa_simd(soa, out);
    EXPECT_EQ(rows.size(), saved.size());
    for (std::size_t i = 0; i < rows.size(); ++i) {
        EXPECT_EQ(rows[i].quantity, saved[i].quantity);
        EXPECT_EQ(rows[i].unit_price_minor, saved[i].unit_price_minor);
        EXPECT_EQ(rows[i].fixed_fee_minor, saved[i].fixed_fee_minor);
    }
    EXPECT_EQ(soa.quantities, soa_copy.quantities);
    EXPECT_EQ(soa.unit_prices_minor, soa_copy.unit_prices_minor);
    EXPECT_EQ(soa.fixed_fees_minor, soa_copy.fixed_fees_minor);
}
