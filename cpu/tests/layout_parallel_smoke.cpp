#include "cpu_research/layout_parallel_experiment.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <limits>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

#include <sched.h>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
namespace exp = cpu_research::experimental;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

std::vector<TariffInput> data(std::size_t count) {
    std::vector<TariffInput> rows(count);
    for (std::size_t i = 0; i < count; ++i) {
        rows[i] = {static_cast<std::int64_t>(1 + i % 23),
                   static_cast<std::int64_t>(50 + (i * 17) % 10'000),
                   static_cast<std::int64_t>((i % 11) * 13)};
    }
    return rows;
}

void check_one(std::size_t count, std::size_t workers,
               exp::ParallelLayout layout, exp::ParallelKernel kernel) {
    const auto aos = data(count);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(count);
    std::vector<std::int64_t> actual(count, -91);
    cpu_research::calculate_aos(aos, expected);
    const std::array<int, 4> cpus{0, 1, 2, 3};
    const auto result = exp::measure_parallel(
        aos, soa, actual, layout, kernel, std::span(cpus).first(workers), 3,
        false); // no affinity needed for portable regression
    require(!result.affinity_verified, "Unexpected pinned regression run");
    require(result.worker_count == workers && result.elapsed_ns > 0,
            "Bad parallel measurement metadata");
    require(actual == expected, "Parallel output differs from reference");
}

void check_exception_priority() {
    auto aos = data(33);
    aos[7].quantity = -1;
    aos[18].quantity = std::numeric_limits<std::int64_t>::max();
    aos[18].unit_price_minor = 2;
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> result(aos.size(), -1);
    std::string expected;
    try {
        (void)cpu_research::calculate_charge(aos[7]);
    } catch (const std::invalid_argument& error) {
        expected = error.what();
    }
    require(!expected.empty(), "Reference negative input did not throw");
    const std::array<int, 4> cpus{0, 1, 2, 3};
    for (const auto layout : {exp::ParallelLayout::aos, exp::ParallelLayout::soa}) {
        for (const auto kernel : {exp::ParallelKernel::scalar_opt, exp::ParallelKernel::simd}) {
            try {
                (void)exp::measure_parallel(aos, soa, result, layout, kernel, cpus, 1, false);
                throw std::runtime_error("Parallel negative input did not throw");
            } catch (const std::invalid_argument& error) {
                require(expected == error.what(), "First exception contract differs");
            }
        }
    }
}

void check_fallback() {
    auto aos = data(19);
    aos[0].quantity = std::numeric_limits<std::int32_t>::max() + 1LL;
    aos[0].unit_price_minor = 1;
    aos[1].quantity = 0;
    aos[2].fixed_fee_minor = std::numeric_limits<std::int64_t>::max() - 3;
    aos[2].quantity = 1;
    aos[2].unit_price_minor = 2;
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(aos.size());
    std::vector<std::int64_t> result(aos.size());
    cpu_research::calculate_aos(aos, expected);
    for (const auto layout : {exp::ParallelLayout::aos, exp::ParallelLayout::soa}) {
        exp::calculate_parallel_range(aos, soa, result, layout,
                                      exp::ParallelKernel::simd, {0, aos.size()});
        require(result == expected, "SIMD fallback differs from reference");
    }
}

void check_ranges() {
    for (const auto count : std::array<std::size_t, 8>{0, 1, 7, 8, 9, 32, 65, 1000001}) {
        for (std::size_t workers = 1; workers <= 4; ++workers) {
            const auto chunks = exp::split_aligned_ranges(count, workers);
            require(chunks.size() == workers, "Wrong work-range count");
            std::size_t cursor = 0;
            for (std::size_t i = 0; i < chunks.size(); ++i) {
                require(chunks[i].begin == cursor, "Gap or overlap in ranges");
                require(chunks[i].end >= cursor && chunks[i].end <= count,
                        "Invalid range endpoint");
                if (i + 1 < chunks.size()) {
                    require(chunks[i].end % 8 == 0, "Non-aligned internal boundary");
                }
                cursor = chunks[i].end;
            }
            require(cursor == count, "Ranges do not cover whole input");
        }
    }
}

void check_real_affinity() {
    cpu_set_t allowed;
    CPU_ZERO(&allowed);
    require(sched_getaffinity(0, sizeof(allowed), &allowed) == 0,
            "sched_getaffinity failed");
    int cpu = -1;
    for (int id = 0; id < CPU_SETSIZE; ++id) {
        if (CPU_ISSET(id, &allowed)) { cpu = id; break; }
    }
    require(cpu >= 0, "No permitted logical CPU");
    const auto aos = data(256);
    const auto soa = cpu_research::make_soa(aos);
    std::vector<std::int64_t> expected(256), output(256);
    cpu_research::calculate_aos(aos, expected);
    const std::array<int, 1> cpus{cpu};
    const auto result = exp::measure_parallel(aos, soa, output,
        exp::ParallelLayout::soa, exp::ParallelKernel::simd, cpus, 2, true);
    require(result.affinity_verified && output == expected,
            "Real CPU affinity smoke failed");
}

} // namespace

int main() {
    try {
        check_ranges();
        check_fallback();
        check_exception_priority();
        for (const auto count : std::array<std::size_t, 10>{0, 1, 2, 3, 7, 8, 9, 65, 257, 1027}) {
            for (const auto workers : std::array<std::size_t, 3>{1, 2, 4}) {
                for (const auto layout : {exp::ParallelLayout::aos, exp::ParallelLayout::soa}) {
                    for (const auto kernel : {exp::ParallelKernel::scalar_opt, exp::ParallelKernel::simd}) {
                        check_one(count, workers, layout, kernel);
                    }
                }
            }
        }
        check_real_affinity();
        std::cout << "CP-1 stage 14 smoke: PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CP-1 stage 14 smoke: FAIL: " << error.what() << '\n';
        return 1;
    }
}
