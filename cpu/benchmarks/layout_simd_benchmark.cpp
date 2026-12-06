#include "cpu_research/layout_simd_experiment.hpp"
#include "cpu_research/layout_call_experiment.hpp"

#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <exception>
#include <iomanip>
#include <iostream>
#include <limits>
#include <span>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
namespace experimental = cpu_research::experimental;
using clock_type = std::chrono::steady_clock;

constexpr std::array<std::string_view, 3> kModes{"baseline_fields", "scalar_opt", "simd"};

struct Options {
    bool soa{};
    std::size_t events{};
    std::size_t passes{};
    std::size_t trials{};
    std::size_t rotation{};
};

std::size_t decimal(std::string_view text, bool allow_zero = false) {
    std::size_t result{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), result);
    if (error != std::errc{} || end != text.data() + text.size() ||
        (!allow_zero && result == 0)) {
        throw std::invalid_argument("Expected a nonnegative/positive decimal integer");
    }
    return result;
}

Options parse(int argc, char** argv) {
    if ((argc - 1) % 2 != 0) {
        throw std::invalid_argument("Use flag/value pairs");
    }
    Options result;
    std::array<bool, 5> seen{};
    for (int i = 1; i < argc; i += 2) {
        const std::string_view name = argv[i];
        const std::string_view value = argv[i + 1];
        std::size_t field = seen.size();
        if (name == "--layout") field = 0;
        else if (name == "--events") field = 1;
        else if (name == "--passes") field = 2;
        else if (name == "--trials") field = 3;
        else if (name == "--rotation") field = 4;
        if (field == seen.size() || seen[field]) {
            throw std::invalid_argument("Unknown or duplicate option");
        }
        seen[field] = true;
        switch (field) {
        case 0:
            if (value != "aos" && value != "soa") {
                throw std::invalid_argument("--layout must be aos or soa");
            }
            result.soa = (value == "soa");
            break;
        case 1: result.events = decimal(value); break;
        case 2: result.passes = decimal(value); break;
        case 3: result.trials = decimal(value); break;
        case 4: result.rotation = decimal(value, true); break;
        default: break;
        }
    }
    if (!std::all_of(seen.begin(), seen.end(), [](bool found) { return found; })) {
        throw std::invalid_argument("All five options are required");
    }
    if (result.events > 10'000'000 || result.passes > 100'000 ||
        result.trials > 100 ||
        result.events > std::numeric_limits<std::size_t>::max() / result.passes) {
        throw std::invalid_argument("Unsupported sizes");
    }
    return result;
}

TariffInput make_row(std::size_t i) {
    // All values intentionally satisfy the 31-bit-factor SIMD fast path.
    // q > 0 avoids the zero-quantity short path; no exception expected.
    return TariffInput{static_cast<std::int64_t>(1 + (i % 23)),
                       static_cast<std::int64_t>(50 + (i * 17) % 10'000),
                       static_cast<std::int64_t>((i % 11) * 13)};
}

struct Data {
    std::vector<TariffInput> aos;
    SoAInputs soa;
    std::vector<std::int64_t> output;
    std::vector<std::int64_t> expected;
};

Data prepare(const Options& options) {
    Data data;
    if (options.soa) {
        data.soa.quantities.resize(options.events);
        data.soa.unit_prices_minor.resize(options.events);
        data.soa.fixed_fees_minor.resize(options.events);
    } else {
        data.aos.resize(options.events);
    }
    data.output.resize(options.events);
    data.expected.resize(options.events);
    for (std::size_t i = 0; i < options.events; ++i) {
        const auto row = make_row(i);
        if (options.soa) {
            data.soa.quantities[i] = row.quantity;
            data.soa.unit_prices_minor[i] = row.unit_price_minor;
            data.soa.fixed_fees_minor[i] = row.fixed_fee_minor;
        } else {
            data.aos[i] = row;
        }
        data.expected[i] = cpu_research::calculate_charge(row);
    }
    return data;
}

void compute(const Options& options, const Data& data, std::size_t mode,
             std::span<std::int64_t> output) {
    if (options.soa) {
        switch (mode) {
        case 0: experimental::calculate_soa_fields(data.soa, output); return;
        case 1: experimental::calculate_soa_scalar_opt(data.soa, output); return;
        case 2: experimental::calculate_soa_simd(data.soa, output); return;
        default: throw std::invalid_argument("Invalid mode");
        }
    }
    switch (mode) {
    case 0: experimental::calculate_aos_fields(data.aos, output); return;
    case 1: experimental::calculate_aos_scalar_opt(data.aos, output); return;
    case 2: experimental::calculate_aos_simd(data.aos, output); return;
    default: throw std::invalid_argument("Invalid mode");
    }
}

std::uint64_t fingerprint(std::span<const std::int64_t> values) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (const auto value : values) {
        hash = (hash ^ static_cast<std::uint64_t>(value)) * 1099511628211ULL;
    }
    return hash;
}

int run(const Options& options) {
    auto data = prepare(options);
    const auto expected_hash = fingerprint(data.expected);
    for (std::size_t mode = 0; mode < kModes.size(); ++mode) {
        compute(options, data, mode, data.output);
        if (data.output != data.expected) {
            throw std::runtime_error("Warmup output differs from reference");
        }
    }

    std::cout << "layout,events,passes,trial,order_index,mode,elapsed_ns,ns_per_charge,fingerprint\n";
    std::cout << std::fixed << std::setprecision(6);
    const auto layout = options.soa ? "soa" : "aos";
    const auto charge_count = options.events * options.passes;
    for (std::size_t trial = 1; trial <= options.trials; ++trial) {
        for (std::size_t position = 0; position < kModes.size(); ++position) {
            const auto mode = (options.rotation + trial - 1 + position) % kModes.size();
            const auto start = clock_type::now();
            for (std::size_t pass = 0; pass < options.passes; ++pass) {
                compute(options, data, mode, data.output);
            }
            const auto end = clock_type::now();
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                end - start).count();
            if (elapsed <= 0 || data.output != data.expected ||
                fingerprint(data.output) != expected_hash) {
                throw std::runtime_error("Timing/output verification failed");
            }
            std::cout << layout << ',' << options.events << ',' << options.passes
                      << ',' << trial << ',' << (position + 1) << ',' << kModes[mode]
                      << ',' << elapsed << ','
                      << static_cast<double>(elapsed) / static_cast<double>(charge_count)
                      << ',' << expected_hash << '\n';
        }
    }
    return 0;
}
} // namespace

int main(int argc, char** argv) {
    try {
        return run(parse(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "layout_simd_benchmark: " << error.what() << '\n';
        return 1;
    }
}
