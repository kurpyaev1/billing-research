#include "cpu_research/layout_batch.hpp"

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
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
namespace experimental = cpu_research::experimental;
using clock_type = std::chrono::steady_clock;

constexpr std::array<std::size_t, 8> kBatchSizes{0, 1, 16, 64, 256, 1024, 4096, 16384};
constexpr std::array<std::string_view, 8> kNames{
    "per_operation", "batch_1", "batch_16", "batch_64", "batch_256",
    "batch_1024", "batch_4096", "batch_16384"};

struct Options {
    bool soa{};
    std::size_t events{};
    std::size_t passes{};
    std::size_t trials{};
    std::size_t rotation{};
};

std::size_t positive(std::string_view text) {
    std::size_t number{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), number);
    if (error != std::errc{} || end != text.data() + text.size() || number == 0) {
        throw std::invalid_argument("Expected a positive decimal integer");
    }
    return number;
}

Options parse(int argc, char** argv) {
    Options options;
    std::array<bool, 5> seen{};
    if ((argc - 1) % 2 != 0) {
        throw std::invalid_argument("Options must be flag/value pairs");
    }
    for (int i = 1; i < argc; i += 2) {
        const std::string_view flag(argv[i]);
        const std::string_view value(argv[i + 1]);
        std::size_t key = seen.size();
        if (flag == "--layout") key = 0;
        else if (flag == "--events") key = 1;
        else if (flag == "--passes") key = 2;
        else if (flag == "--trials") key = 3;
        else if (flag == "--rotation") key = 4;
        if (key == seen.size() || seen[key]) {
            throw std::invalid_argument("Unknown or duplicate option");
        }
        seen[key] = true;
        switch (key) {
        case 0:
            if (value != "aos" && value != "soa") {
                throw std::invalid_argument("Layout must be aos or soa");
            }
            options.soa = (value == "soa");
            break;
        case 1: options.events = positive(value); break;
        case 2: options.passes = positive(value); break;
        case 3: options.trials = positive(value); break;
        case 4:
            // Zero is a valid rotation; parse as an unsigned integer.
            {
                const auto [end, error] = std::from_chars(value.data(),
                    value.data() + value.size(), options.rotation);
                if (error != std::errc{} || end != value.data() + value.size()) {
                    throw std::invalid_argument("Rotation must be nonnegative");
                }
            }
            break;
        default: break;
        }
    }
    if (!std::all_of(seen.begin(), seen.end(), [](bool value) { return value; })) {
        throw std::invalid_argument("All five options are required");
    }
    if (options.events < 1 || options.events > 1'000'000 || options.passes > 100'000 ||
        options.trials > 100 ||
        options.events > std::numeric_limits<std::size_t>::max() / options.passes) {
        throw std::invalid_argument("Unsupported events/passes/trials");
    }
    return options;
}

TariffInput make_row(std::size_t i) {
    return TariffInput{7,
                       static_cast<std::int64_t>(101 + (i * 17) % 997),
                       static_cast<std::int64_t>((i % 13) * 7)};
}

struct Data {
    std::vector<TariffInput> aos;
    SoAInputs soa;
    std::vector<std::int64_t> result;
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
    data.result.resize(options.events);
    data.expected.resize(options.events);
    for (std::size_t i = 0; i < options.events; ++i) {
        const auto input = make_row(i);
        if (options.soa) {
            data.soa.quantities[i] = input.quantity;
            data.soa.unit_prices_minor[i] = input.unit_price_minor;
            data.soa.fixed_fees_minor[i] = input.fixed_fee_minor;
        } else {
            data.aos[i] = input;
        }
        data.expected[i] = cpu_research::calculate_charge(input);
    }
    return data;
}

void compute(const Options& options, const Data& data,
             std::size_t batch_size, std::span<std::int64_t> output) {
    if (options.soa) {
        if (batch_size == 0) experimental::calculate_soa_per_operation(data.soa, output);
        else experimental::calculate_soa_batched(data.soa, output, batch_size);
    } else {
        if (batch_size == 0) experimental::calculate_aos_per_operation(data.aos, output);
        else experimental::calculate_aos_batched(data.aos, output, batch_size);
    }
}

std::uint64_t fingerprint(std::span<const std::int64_t> result) {
    std::uint64_t hash = 14695981039346656037ULL;
    for (const auto value : result) {
        hash = (hash ^ static_cast<std::uint64_t>(value)) * 1099511628211ULL;
    }
    return hash;
}

int run(const Options& options) {
    auto data = prepare(options);
    const auto expected_hash = fingerprint(data.expected);
    // Prewarm all modes before measuring, avoiding first-use instruction/data costs.
    for (const auto batch_size : kBatchSizes) {
        compute(options, data, batch_size, data.result);
        if (data.result != data.expected) throw std::runtime_error("Prewarm results differ");
    }
    std::cout << "layout,events,passes,trial,order_index,mode,batch_size,elapsed_ns,ns_per_charge,fingerprint\n";
    std::cout << std::fixed << std::setprecision(6);
    const auto layout = options.soa ? "soa" : "aos";
    const auto charge_count = options.events * options.passes;
    for (std::size_t trial = 1; trial <= options.trials; ++trial) {
        // Every trial visits all cases; rotation reduces position/cpu-temperature bias.
        for (std::size_t position = 0; position < kBatchSizes.size(); ++position) {
            const auto index = (trial - 1 + options.rotation + position) % kBatchSizes.size();
            const auto batch_size = kBatchSizes[index];
            const auto started = clock_type::now();
            for (std::size_t pass = 0; pass < options.passes; ++pass) {
                compute(options, data, batch_size, data.result);
            }
            const auto finished = clock_type::now();
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count();
            if (elapsed <= 0 || data.result != data.expected ||
                fingerprint(data.result) != expected_hash) {
                throw std::runtime_error("Invalid timing or mismatch with reference results");
            }
            const auto ns_per_charge = static_cast<double>(elapsed) / static_cast<double>(charge_count);
            std::cout << layout << ',' << options.events << ',' << options.passes << ','
                      << trial << ',' << (position + 1) << ',' << kNames[index] << ','
                      << batch_size << ',' << elapsed << ',' << ns_per_charge << ','
                      << expected_hash << '\n';
        }
    }
    return 0;
}

} // namespace

int main(int argc, char** argv) {
    try {
        return run(parse(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "layout_batch_benchmark: " << error.what() << '\n';
        return 1;
    }
}
