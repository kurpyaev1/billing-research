#include "cpu_research/tariff.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <stdexcept>

namespace {
using cpu_research::TariffInput;
using cpu_research::calculate_charge;

constexpr std::int64_t max_value = std::numeric_limits<std::int64_t>::max();
constexpr std::int64_t min_value = std::numeric_limits<std::int64_t>::min();
}  // namespace

TEST(TariffValue, Regular) {
    const TariffInput input{3, 12500, 500};
    EXPECT_EQ(calculate_charge(input), 38000);
}

TEST(TariffValue, AllZero) {
    const TariffInput input{0, 0, 0};
    EXPECT_EQ(calculate_charge(input), 0);
}

TEST(TariffValue, ZeroQuantity) {
    const TariffInput input{0, 12500, 500};
    EXPECT_EQ(calculate_charge(input), 500);
}

TEST(TariffValue, ZeroPrice) {
    const TariffInput input{3, 0, 500};
    EXPECT_EQ(calculate_charge(input), 500);
}

TEST(TariffValue, ZeroFee) {
    const TariffInput input{3, 12500, 0};
    EXPECT_EQ(calculate_charge(input), 37500);
}

TEST(TariffValue, MaxPrice) {
    const TariffInput input{1, max_value, 0};
    EXPECT_EQ(calculate_charge(input), max_value);
}

TEST(TariffValue, MaxQuantity) {
    const TariffInput input{max_value, 1, 0};
    EXPECT_EQ(calculate_charge(input), max_value);
}

TEST(TariffValue, ZeroTimesMax) {
    const TariffInput input{0, max_value, max_value};
    EXPECT_EQ(calculate_charge(input), max_value);
}

TEST(TariffValue, MaxTimesZero) {
    const TariffInput input{max_value, 0, max_value};
    EXPECT_EQ(calculate_charge(input), max_value);
}

TEST(TariffValue, AdditionExactLimit) {
    const TariffInput input{1, max_value - 1, 1};
    EXPECT_EQ(calculate_charge(input), max_value);
}

TEST(TariffValue, ProductPlusFeeLimit) {
    const TariffInput input{max_value / 2, 2, 1};
    EXPECT_EQ(calculate_charge(input), max_value);
}

// 5 cases where negative input must be rejected.
TEST(TariffInvalid, NegativeQuantity) {
    const TariffInput input{-1, 100, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
}

TEST(TariffInvalid, NegativePrice) {
    const TariffInput input{1, -1, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
}

TEST(TariffInvalid, NegativeFee) {
    const TariffInput input{1, 100, -1};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
}

TEST(TariffInvalid, MinQuantity) {
    const TariffInput input{min_value, 0, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
}

TEST(TariffInvalid, NegativePriceWithZeroQuantity) {
    const TariffInput input{0, -1, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::invalid_argument);
}

// 4 cases where a nonnegative calculation exceeds int64_t.
TEST(TariffOverflow, MultiplicationOverflow) {
    const TariffInput input{max_value, 2, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
}

TEST(TariffOverflow, MultiplicationJustOverLimit) {
    const TariffInput input{max_value / 2 + 1, 2, 0};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
}

TEST(TariffOverflow, AdditionOverflow) {
    const TariffInput input{1, max_value, 1};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
}

TEST(TariffOverflow, ProductPlusFeeOverflow) {
    const TariffInput input{max_value / 2, 2, 2};
    EXPECT_THROW(static_cast<void>(calculate_charge(input)), std::overflow_error);
}
