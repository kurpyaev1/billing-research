#include "cpu_research/layout_parallel_experiment.hpp"

#include <gtest/gtest.h>

#include <sched.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using cpu_research::TariffInput;
namespace exp = cpu_research::experimental;

std::vector<TariffInput> rows(std::size_t count) {
    std::vector<TariffInput> result(count);
    for (std::size_t i = 0; i < count; ++i) {
        result[i] = {static_cast<std::int64_t>(1 + i % 17),
                     static_cast<std::int64_t>(5 + i % 199),
                     static_cast<std::int64_t>(i % 7)};
    }
    return result;
}

TEST(LayoutParallel, RangesCoverDataWithoutOverlap) {
    for (const auto count : std::array<std::size_t, 9>{0, 1, 7, 8, 9, 63, 64, 65, 1000000}) {
        for (std::size_t workers = 1; workers <= 4; ++workers) {
            const auto range = exp::split_aligned_ranges(count, workers);
            ASSERT_EQ(range.size(), workers);
            std::size_t last = 0;
            for (std::size_t i = 0; i < workers; ++i) {
                EXPECT_EQ(range[i].begin, last);
                EXPECT_GE(range[i].end, last);
                if (i + 1 < workers) EXPECT_EQ(range[i].end % 8, 0U);
                last = range[i].end;
            }
            EXPECT_EQ(last, count);
        }
    }
}

TEST(LayoutParallel, RejectsInvalidWorkerCount) {
    EXPECT_THROW((void)exp::split_aligned_ranges(64, 0), std::invalid_argument);
    EXPECT_THROW((void)exp::split_aligned_ranges(64, 257), std::invalid_argument);
}

TEST(LayoutParallel, RejectsInvalidShapes) {
    auto aos = rows(16);
    auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> out(16);
    soa.quantities.pop_back();
    const std::array<int, 1> cpus{0};
    EXPECT_THROW((void)exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::aos, exp::ParallelKernel::simd, cpus, 1, false),
        std::invalid_argument);
}

TEST(LayoutParallel, RejectsDuplicateCPUs) {
    const auto aos = rows(16);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> out(16);
    const std::array<int, 2> cpus{0, 0};
    EXPECT_THROW((void)exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, cpus, 1, false),
        std::invalid_argument);
}

TEST(LayoutParallel, RejectsZeroPasses) {
    const auto aos = rows(16);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> out(16);
    const std::array<int, 1> cpus{0};
    EXPECT_THROW((void)exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::scalar_opt, cpus, 0, false),
        std::invalid_argument);
}

TEST(LayoutParallel, RejectsInvalidRange) {
    const auto aos = rows(8);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> out(8);
    EXPECT_THROW(exp::calculate_parallel_range(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, {6, 9}), std::out_of_range);
}

TEST(LayoutParallel, ScalarAndSimdEqualReferenceAtOddSize) {
    const auto aos = rows(1027);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(1027), result(1027);
    cpu_research::calculate_aos(aos, expected);
    for (const auto layout : {exp::ParallelLayout::aos, exp::ParallelLayout::soa}) {
        for (const auto kernel : {exp::ParallelKernel::scalar_opt, exp::ParallelKernel::simd}) {
            for (auto range : exp::split_aligned_ranges(aos.size(), 4)) {
                exp::calculate_parallel_range(aos, soa, result, layout, kernel, range);
            }
            EXPECT_EQ(result, expected);
        }
    }
}

TEST(LayoutParallel, PreservesSimdFallbackForLargeFactors) {
    auto aos = rows(9);
    aos[0].quantity = std::numeric_limits<std::int32_t>::max() + 1LL;
    aos[0].unit_price_minor = 1;
    aos[1].quantity = 0;
    aos[2].quantity = 1;
    aos[2].unit_price_minor = 5;
    aos[2].fixed_fee_minor = std::numeric_limits<std::int64_t>::max() - 5;
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(9), out(9);
    cpu_research::calculate_aos(aos, expected);
    exp::calculate_parallel_range(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, {0, 9});
    EXPECT_EQ(out, expected);
}

TEST(LayoutParallel, PropagatesFirstNegativeErrorAcrossWorkers) {
    auto aos = rows(35);
    aos[2].quantity = -1;
    aos[30].quantity = std::numeric_limits<std::int64_t>::max();
    aos[30].unit_price_minor = 2;
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> out(35);
    std::string expected;
    try { (void)cpu_research::calculate_charge(aos[2]); }
    catch (const std::invalid_argument& ex) { expected = ex.what(); }
    ASSERT_FALSE(expected.empty());
    const std::array<int, 4> cpus{0, 1, 2, 3};
    for (const auto layout : {exp::ParallelLayout::aos, exp::ParallelLayout::soa}) {
        for (const auto kernel : {exp::ParallelKernel::scalar_opt, exp::ParallelKernel::simd}) {
            try {
                (void)exp::measure_parallel(aos, soa, out, layout, kernel, cpus, 1, false);
                FAIL() << "Expected invalid_argument";
            } catch (const std::invalid_argument& ex) {
                EXPECT_EQ(ex.what(), expected);
            }
        }
    }
}

TEST(LayoutParallel, RealOneThreadAffinity) {
    cpu_set_t allowed;
    CPU_ZERO(&allowed);
    ASSERT_EQ(sched_getaffinity(0, sizeof(allowed), &allowed), 0);
    int cpu = -1;
    for (int id = 0; id < CPU_SETSIZE; ++id) {
        if (CPU_ISSET(id, &allowed)) { cpu = id; break; }
    }
    ASSERT_GE(cpu, 0);
    const auto aos = rows(128);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(128), out(128);
    cpu_research::calculate_aos(aos, expected);
    const std::array<int, 1> cpus{cpu};
    const auto m = exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, cpus, 2, true);
    EXPECT_TRUE(m.affinity_verified);
    EXPECT_EQ(out, expected);
}

TEST(LayoutParallel, TwoWorkersProduceSameAoSScalarResult) {
    const auto aos = rows(257);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(257), out(257);
    cpu_research::calculate_aos(aos, expected);
    const std::array<int, 2> cpus{0, 1};
    const auto m = exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::aos, exp::ParallelKernel::scalar_opt, cpus, 2, false);
    EXPECT_EQ(m.worker_count, 2U);
    EXPECT_EQ(out, expected);
}

TEST(LayoutParallel, FourWorkersProduceSameSoASimdResult) {
    const auto aos = rows(260);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(260), out(260);
    cpu_research::calculate_aos(aos, expected);
    const std::array<int, 4> cpus{0, 1, 2, 3};
    const auto m = exp::measure_parallel(aos, soa, out,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, cpus, 2, false);
    EXPECT_EQ(m.worker_count, 4U);
    EXPECT_EQ(out, expected);
}

} // namespace
