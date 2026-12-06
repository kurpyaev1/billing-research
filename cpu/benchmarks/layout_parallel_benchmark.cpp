#include "cpu_research/layout_parallel_experiment.hpp"

#include <algorithm>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
using cpu_research::TariffInput;
using cpu_research::SoAInputs;
namespace exp = cpu_research::experimental;

struct Options {
    std::string layout;
    std::string kernel;
    std::string profile;
    std::size_t events{};
    std::size_t passes{};
    std::vector<int> cpus;
    bool pin{true};
};

std::size_t positive(std::string_view text, bool allow_zero = false) {
    std::size_t value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size() ||
        (!allow_zero && value == 0)) {
        throw std::invalid_argument("Invalid decimal integer: " + std::string(text));
    }
    return value;
}

std::vector<int> parse_cpus(std::string_view values) {
    std::vector<int> result;
    while (!values.empty()) {
        const auto sep = values.find(',');
        const auto part = values.substr(0, sep);
        const auto id = positive(part, true);
        if (id > 1023) throw std::invalid_argument("Invalid CPU index");
        result.push_back(static_cast<int>(id));
        if (sep == std::string_view::npos) break;
        values.remove_prefix(sep + 1);
    }
    if (result.empty() || result.size() > 4) {
        throw std::invalid_argument("Expected one to four comma-separated CPU IDs");
    }
    return result;
}

std::string join_cpus(const std::vector<int>& cpus) {
    std::string result;
    for (const int cpu : cpus) {
        if (!result.empty()) result += ';';
        result += std::to_string(cpu);
    }
    return result;
}

Options parse(int argc, char** argv) {
    Options result;
    if ((argc - 1) % 2 != 0) {
        throw std::invalid_argument("Options must be --name value pairs");
    }
    unsigned mask = 0;
    for (int i = 1; i < argc; i += 2) {
        const std::string_view flag = argv[i];
        const std::string_view value = argv[i + 1];
        unsigned bit{};
        if (flag == "--layout") {
            bit = 1;
            if (value != "aos" && value != "soa") {
                throw std::invalid_argument("--layout expects aos or soa");
            }
            result.layout = value;
        } else if (flag == "--kernel") {
            bit = 2;
            if (value != "scalar_opt" && value != "simd") {
                throw std::invalid_argument("--kernel expects scalar_opt or simd");
            }
            result.kernel = value;
        } else if (flag == "--profile") {
            bit = 4;
            if (value != "single" && value != "two_cores" &&
                value != "smt_siblings" && value != "four_threads") {
                throw std::invalid_argument("Unknown topology profile");
            }
            result.profile = value;
        } else if (flag == "--events") {
            bit = 8;
            result.events = positive(value);
        } else if (flag == "--passes") {
            bit = 16;
            result.passes = positive(value);
        } else if (flag == "--cpus") {
            bit = 32;
            result.cpus = parse_cpus(value);
        } else if (flag == "--pin") {
            bit = 64;
            if (value != "0" && value != "1") {
                throw std::invalid_argument("--pin must be 0 or 1");
            }
            result.pin = value == "1";
        } else {
            throw std::invalid_argument("Unknown option: " + std::string(flag));
        }
        if ((mask & bit) != 0) {
            throw std::invalid_argument("Repeated option: " + std::string(flag));
        }
        mask |= bit;
    }
    if ((mask & 63U) != 63U) {
        throw std::invalid_argument("Required: --layout --kernel --profile --events --passes --cpus");
    }
    const std::size_t expected_count = result.profile == "single" ? 1
         : result.profile == "four_threads" ? 4 : 2;
    if (result.cpus.size() != expected_count) {
        throw std::invalid_argument("CPU list size does not match profile");
    }
    if (result.events < 256 || result.events > 10'000'000 ||
        result.passes > 100'000 ||
        result.events > std::numeric_limits<std::size_t>::max() / result.passes) {
        throw std::invalid_argument("Unsupported workload size");
    }
    return result;
}

TariffInput make_row(std::size_t i) {
    return {static_cast<std::int64_t>(1 + i % 23),
            static_cast<std::int64_t>(50 + (i * 17) % 10'000),
            static_cast<std::int64_t>((i % 11) * 13)};
}

std::uint64_t fingerprint(std::span<const std::int64_t> output) {
    std::uint64_t result = 14695981039346656037ULL;
    for (const auto value : output) {
        result ^= static_cast<std::uint64_t>(value);
        result *= 1099511628211ULL;
    }
    return result;
}

// std::vector<int64_t> is not guaranteed to start at a 64-byte boundary.
// This separate aligned output buffer ensures disjoint chunks cannot
// false-share an output cache line when boundaries are multiples of 8.
class AlignedOutput {
public:
    explicit AlignedOutput(std::size_t count) : count_(count) {
        constexpr std::size_t alignment = 64;
        if (count > (std::numeric_limits<std::size_t>::max() - alignment) / sizeof(std::int64_t)) {
            throw std::overflow_error("Output byte size overflow");
        }
        const std::size_t bytes = ((count * sizeof(std::int64_t) + alignment - 1) /
                                   alignment) * alignment;
        data_.reset(static_cast<std::int64_t*>(std::aligned_alloc(alignment, bytes)));
        if (!data_) throw std::bad_alloc();
    }

    std::span<std::int64_t> view() { return {data_.get(), count_}; }

private:
    std::unique_ptr<std::int64_t, decltype(&std::free)> data_{nullptr, &std::free};
    std::size_t count_{};
};

} // namespace

int main(int argc, char** argv) {
    try {
        const auto opts = parse(argc, argv);
        std::vector<TariffInput> aos(opts.events);
        for (std::size_t i = 0; i < opts.events; ++i) aos[i] = make_row(i);
        const SoAInputs soa = cpu_research::make_soa(aos);
        std::vector<std::int64_t> expected(opts.events);
        cpu_research::calculate_aos(aos, expected); // independent reference
        const auto reference_hash = fingerprint(expected);
        AlignedOutput storage(opts.events);
        const auto output = storage.view();
        if (reinterpret_cast<std::uintptr_t>(output.data()) % 64 != 0) {
            throw std::runtime_error("Output array is not cache-line aligned");
        }
        const auto layout = opts.layout == "aos" ? exp::ParallelLayout::aos
                                                   : exp::ParallelLayout::soa;
        const auto kernel = opts.kernel == "simd" ? exp::ParallelKernel::simd
                                                  : exp::ParallelKernel::scalar_opt;
        const auto measurement = exp::measure_parallel(
            aos, soa, output, layout, kernel, opts.cpus, opts.passes, opts.pin);
        if (!std::equal(expected.begin(), expected.end(), output.begin())) {
            throw std::runtime_error("Parallel output differs from reference calculation");
        }
        const auto result_hash = fingerprint(output);
        if (result_hash != reference_hash) {
            throw std::runtime_error("Parallel fingerprint differs from reference");
        }
        const auto total = static_cast<long double>(opts.events) * opts.passes;
        const auto ns_per_charge = static_cast<long double>(measurement.elapsed_ns) / total;
        const auto millions_per_second = total * 1.0e3L /
                                         static_cast<long double>(measurement.elapsed_ns);
        std::cout << "layout,kernel,profile,events,passes,threads,cpus,pinned,"
                     "elapsed_ns,ns_per_charge,million_charges_per_second,fingerprint\n";
        std::cout << opts.layout << ',' << opts.kernel << ',' << opts.profile << ','
                  << opts.events << ',' << opts.passes << ',' << measurement.worker_count
                  << ',' << join_cpus(opts.cpus) << ','
                  << (measurement.affinity_verified ? 1 : 0) << ','
                  << measurement.elapsed_ns << ','
                  << std::fixed << std::setprecision(7)
                  << ns_per_charge << ',' << millions_per_second << ','
                  << result_hash << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CP-1 stage 14 benchmark: " << error.what() << '\n';
        return 1;
    }
}
