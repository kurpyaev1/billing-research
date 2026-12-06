#include "cpu_research/layout_call_experiment.hpp"

#include <array>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <span>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using cpu_research::TariffInput;
using clock_type = std::chrono::steady_clock;

constexpr std::array<std::string_view, 4> names{
    "aos_ref", "soa_ref", "aos_values", "soa_values"
};

std::size_t positive_integer(const char* arg) {
    const std::string_view text{arg};
    std::size_t value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size() || value == 0) {
        throw std::invalid_argument("Arguments must be positive integers");
    }
    return value;
}

std::vector<TariffInput> make_data(std::size_t count) {
    std::vector<TariffInput> rows(count);
    for (std::size_t i = 0; i < count; ++i) {
        rows[i] = {static_cast<std::int64_t>(i % 23),
                   static_cast<std::int64_t>(50 + (i * 17) % 10000),
                   static_cast<std::int64_t>((i % 11) * 13)};
    }
    return rows;
}

std::uint64_t fingerprint(std::span<const std::int64_t> output) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (const auto value : output) {
        hash = (hash ^ static_cast<std::uint64_t>(value)) * 1099511628211ULL;
    }
    return hash;
}

int run(std::size_t count, std::size_t trials) {
    if (count < 10'000 || count > 10'000'000 || trials > 100) {
        throw std::invalid_argument("Allowed: 10000..10000000 events, 1..100 trials");
    }

    const auto rows = make_data(count);
    const auto columns = cpu_research::make_soa(rows);
    std::vector<std::int64_t> expected(count);
    cpu_research::calculate_aos(rows, expected);
    const auto expected_hash = fingerprint(expected);

    // Four separate, preallocated output vectors: no allocations in timed regions.
    std::array<std::vector<std::int64_t>, 4> outputs;
    for (auto& output : outputs) {
        output.resize(count);
    }

    const auto execute = [&](std::size_t variant) {
        switch (variant) {
            case 0: cpu_research::calculate_aos(rows, outputs[0]); break;
            case 1: cpu_research::calculate_soa(columns, outputs[1]); break;
            case 2: cpu_research::experimental::calculate_aos_fields(rows, outputs[2]); break;
            case 3: cpu_research::experimental::calculate_soa_fields(columns, outputs[3]); break;
            default: throw std::logic_error("Invalid experiment variant");
        }
    };

    // Identical warmup count for all four paths. They use the same test data.
    for (int warmup = 0; warmup < 2; ++warmup) {
        for (std::size_t variant = 0; variant < names.size(); ++variant) {
            execute(variant);
        }
    }
    for (const auto& output : outputs) {
        if (output != expected) {
            throw std::runtime_error("Warmup results do not match reference");
        }
    }

    std::cout << "variant,events,trial,order_index,elapsed_ns,events_per_second,fingerprint\n";
    std::cout << std::fixed << std::setprecision(2);
    for (std::size_t trial = 1; trial <= trials; ++trial) {
        // Rotate order to avoid giving one variant a fixed position every time.
        for (std::size_t order_index = 0; order_index < names.size(); ++order_index) {
            const auto variant = (trial - 1 + order_index) % names.size();
            const auto begin = clock_type::now();
            execute(variant);
            const auto finish = clock_type::now();
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                finish - begin).count();
            if (elapsed <= 0) {
                throw std::runtime_error("Elapsed time is below clock resolution");
            }
            // Correctness and fingerprint checking are outside the timed interval.
            if (outputs[variant] != expected || fingerprint(outputs[variant]) != expected_hash) {
                throw std::runtime_error("Measured output differs from reference");
            }
            const auto throughput = 1e9 * static_cast<double>(count) /
                                    static_cast<double>(elapsed);
            std::cout << names[variant] << ',' << count << ',' << trial << ','
                      << order_index + 1 << ',' << elapsed << ',' << throughput << ','
                      << expected_hash << '\n';
        }
    }
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 3) {
            throw std::invalid_argument("Usage: layout_call_benchmark [events] [trials]");
        }
        const auto count = argc > 1 ? positive_integer(argv[1]) : std::size_t{1'000'000};
        const auto trials = argc > 2 ? positive_integer(argv[2]) : std::size_t{7};
        return run(count, trials);
    } catch (const std::exception& error) {
        std::cerr << "layout_call_benchmark: " << error.what() << '\n';
        return 1;
    }
}
