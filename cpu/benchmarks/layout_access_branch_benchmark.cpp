#include "cpu_research/layout_access_branch.hpp"

#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#if defined(__linux__)
#include <fcntl.h>
#include <poll.h>
#include <unistd.h>
#endif

namespace {
using cpu_research::TariffInput;
using clock_type = std::chrono::steady_clock;
namespace experimental = cpu_research::experimental;
constexpr std::uint64_t seed = 0xC0FFEE0D15EA5E11ULL;

struct Options {
    std::string experiment;
    std::string layout;
    std::string mode;
    std::size_t events{0};
    std::size_t passes{0};
    std::string perf_control;
    std::string perf_ack;
};

std::size_t parse_positive(std::string_view text) {
    std::size_t number{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), number);
    if (error != std::errc{} || end != text.data() + text.size() || number == 0) {
        throw std::invalid_argument("Option must be a positive integer");
    }
    return number;
}

Options parse(int argc, char** argv) {
    Options options;
    std::array<bool, 7> seen{};
    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) throw std::invalid_argument("Each option needs a value");
        const std::string_view flag(argv[i]);
        const std::string_view val(argv[i + 1]);
        std::size_t key = 7;
        if (flag == "--experiment") key = 0;
        else if (flag == "--layout") key = 1;
        else if (flag == "--mode") key = 2;
        else if (flag == "--events") key = 3;
        else if (flag == "--passes") key = 4;
        else if (flag == "--perf-control") key = 5;
        else if (flag == "--perf-ack") key = 6;
        if (key >= seen.size() || seen[key]) {
            throw std::invalid_argument("Unknown or duplicate command-line option");
        }
        seen[key] = true;
        switch (key) {
        case 0: options.experiment = val; break;
        case 1: options.layout = val; break;
        case 2: options.mode = val; break;
        case 3: options.events = parse_positive(val); break;
        case 4: options.passes = parse_positive(val); break;
        case 5: options.perf_control = val; break;
        case 6: options.perf_ack = val; break;
        default: break;
        }
    }
    for (std::size_t key = 0; key < 5; ++key) {
        if (!seen[key]) throw std::invalid_argument("Missing required command-line option");
    }
    if (options.events < 256 || options.events > 1'000'000 || options.passes > 100'000 ||
        options.events > std::numeric_limits<std::size_t>::max() / options.passes) {
        throw std::invalid_argument("Invalid events/passes (N=256..1000000, passes=1..100000)");
    }
    if (seen[5] != seen[6] || (seen[5] && (options.perf_control.empty() || options.perf_ack.empty()))) {
        throw std::invalid_argument("Both nonempty perf FIFO paths are required");
    }
    if (options.experiment == "locality") {
        if (options.layout != "aos" && options.layout != "soa") {
            throw std::invalid_argument("Locality layout must be aos or soa");
        }
        if (options.mode != "direct" && options.mode != "indexed" && options.mode != "shuffled") {
            throw std::invalid_argument("Locality mode must be direct, indexed, shuffled");
        }
    } else if (options.experiment == "branch") {
        if (options.layout != "aos") throw std::invalid_argument("Branch experiments use only aos");
        if (options.mode != "all_zero" && options.mode != "all_nonzero" &&
            options.mode != "alternating" && options.mode != "shuffled50") {
            throw std::invalid_argument("Invalid branch distribution");
        }
        if (options.events % 2 != 0) throw std::invalid_argument("Branch size must be even");
    } else {
        throw std::invalid_argument("Experiment must be locality or branch");
    }
    return options;
}

// Expected five bytes including the NUL terminator from the perf version used
// on Mac mini. Handle partial FIFO reads; do not time the control handshake.
class PerfGate {
public:
    PerfGate(const std::string& control_path, const std::string& ack_path) {
#if defined(__linux__)
        ctl_ = ::open(control_path.c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
        if (ctl_ < 0) throw std::runtime_error("Cannot open perf control FIFO: " + std::string(std::strerror(errno)));
        ack_ = ::open(ack_path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (ack_ < 0) {
            const auto reason = std::string(std::strerror(errno));
            ::close(ctl_);
            ctl_ = -1;
            throw std::runtime_error("Cannot open perf acknowledgment FIFO: " + reason);
        }
#else
        (void)control_path;
        (void)ack_path;
        throw std::runtime_error("Perf FIFO requires Linux");
#endif
    }
    ~PerfGate() {
#if defined(__linux__)
        if (ack_ >= 0) ::close(ack_);
        if (ctl_ >= 0) ::close(ctl_);
#endif
    }
    PerfGate(const PerfGate&) = delete;
    PerfGate& operator=(const PerfGate&) = delete;
    void enable() { send("enable\n"); }
    void disable() { send("disable\n"); }
private:
    void send(const char* command) {
#if defined(__linux__)
        const auto size = std::strlen(command);
        ssize_t written;
        do { written = ::write(ctl_, command, size); } while (written < 0 && errno == EINTR);
        if (written != static_cast<ssize_t>(size)) throw std::runtime_error("Cannot write perf command");
        constexpr char expected[] = "ack\n";
        std::array<char, sizeof(expected)> answer{};
        std::size_t offset = 0;
        while (offset < answer.size()) {
            struct pollfd descriptor{ack_, POLLIN, 0};
            int ready;
            do { ready = ::poll(&descriptor, 1, 10000); } while (ready < 0 && errno == EINTR);
            if (ready <= 0 || (descriptor.revents & POLLIN) == 0) {
                throw std::runtime_error("Timeout waiting for perf acknowledgment");
            }
            const auto got = ::read(ack_, answer.data() + offset, answer.size() - offset);
            if (got < 0 && (errno == EINTR || errno == EAGAIN)) continue;
            if (got <= 0) throw std::runtime_error("Cannot read perf acknowledgment");
            offset += static_cast<std::size_t>(got);
        }
        if (std::memcmp(answer.data(), expected, answer.size()) != 0) {
            throw std::runtime_error("Unexpected perf acknowledgment");
        }
#else
        (void)command;
        throw std::runtime_error("Perf FIFO requires Linux");
#endif
    }
    int ctl_{-1};
    int ack_{-1};
};

// A commutative fingerprint: same number and values even after changing input
// order. Exact per-result validation below is stronger than this fingerprint.
std::uint64_t mix(std::uint64_t z) {
    z += 0x9E3779B97F4A7C15ULL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

std::uint64_t order_hash(std::span<const std::uint32_t> order, std::size_t n) {
    std::uint64_t result = 14695981039346656037ULL;
    for (std::size_t i = 0; i < n; ++i) {
        const auto index = order.empty() ? static_cast<std::uint32_t>(i) : order[i];
        result = (result ^ index) * 1099511628211ULL;
    }
    return result;
}

TariffInput locality_input(std::size_t i) {
    return {7,
            static_cast<std::int64_t>(101 + (i * 17) % 997),
            static_cast<std::int64_t>((i % 13) * 7)};
}

experimental::BranchPattern branch_pattern(const std::string& mode) {
    if (mode == "all_zero") return experimental::BranchPattern::AllZero;
    if (mode == "all_nonzero") return experimental::BranchPattern::AllNonzero;
    if (mode == "alternating") return experimental::BranchPattern::Alternating;
    return experimental::BranchPattern::ShuffledHalf;
}

struct Data {
    std::vector<TariffInput> aos;
    cpu_research::SoAInputs soa;
    std::vector<std::uint32_t> order;
    std::vector<std::int64_t> output;
};

Data prepare(const Options& options) {
    Data data;
    const auto n = options.events;
    if (options.experiment == "branch") {
        data.aos = experimental::make_branch_inputs(n, branch_pattern(options.mode), seed);
    } else if (options.layout == "aos") {
        data.aos.resize(n);
        for (std::size_t i = 0; i < n; ++i) data.aos[i] = locality_input(i);
    } else {
        data.soa.quantities.resize(n);
        data.soa.unit_prices_minor.resize(n);
        data.soa.fixed_fees_minor.resize(n);
        for (std::size_t i = 0; i < n; ++i) {
            const auto row = locality_input(i);
            data.soa.quantities[i] = row.quantity;
            data.soa.unit_prices_minor[i] = row.unit_price_minor;
            data.soa.fixed_fees_minor[i] = row.fixed_fee_minor;
        }
    }
    if (options.experiment == "locality" && options.mode != "direct") {
        data.order = experimental::make_index_order(n, options.mode == "shuffled", seed);
        // Explicit validation outside the timed interval: no invalid index can reach
        // the unchecked indexed kernels.
        std::vector<unsigned char> seen(n, 0);
        for (const auto index : data.order) {
            if (index >= n || seen[index]) throw std::runtime_error("Invalid index permutation");
            seen[index] = 1;
        }
    }
    data.output.resize(n);
    return data;
}

// Separate outer-pass dispatch keeps scenario comparisons independent of CLI
// string parsing or branches in the per-charge loop.
void compute(const Options& options, const Data& data, std::span<std::int64_t> output) {
    if (options.experiment == "branch" || (options.layout == "aos" && options.mode == "direct")) {
        experimental::calculate_aos_fields(data.aos, output);
    } else if (options.layout == "soa" && options.mode == "direct") {
        experimental::calculate_soa_fields(data.soa, output);
    } else if (options.layout == "aos") {
        experimental::calculate_aos_indexed(data.aos, data.order, output);
    } else {
        experimental::calculate_soa_indexed(data.soa, data.order, output);
    }
}

std::uint64_t validate(const Options& options, const Data& data) {
    std::uint64_t fingerprint{};
    for (std::size_t pos = 0; pos < options.events; ++pos) {
        const auto index = (options.experiment == "locality" && !data.order.empty())
                           ? data.order[pos] : pos;
        const auto input = options.layout == "aos"
            ? data.aos[index]
            : TariffInput{data.soa.quantities[index], data.soa.unit_prices_minor[index],
                          data.soa.fixed_fees_minor[index]};
        const auto expected = cpu_research::calculate_charge(input);
        if (data.output[pos] != expected) {
            throw std::runtime_error("Result mismatch at position " + std::to_string(pos));
        }
        fingerprint += mix(static_cast<std::uint64_t>(expected));
    }
    return fingerprint;
}

int run(const Options& options) {
    Data data = prepare(options);
    for (int i = 0; i < 2; ++i) compute(options, data, data.output);
    const auto expected = validate(options, data);

    std::unique_ptr<PerfGate> gate;
    if (!options.perf_control.empty()) {
        gate = std::make_unique<PerfGate>(options.perf_control, options.perf_ack);
        gate->enable();
    }
    const auto begin = clock_type::now();
    for (std::size_t pass = 0; pass < options.passes; ++pass) {
        compute(options, data, data.output);
    }
    const auto finish = clock_type::now();
    if (gate) gate->disable();

    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(finish - begin).count();
    if (elapsed <= 0 || validate(options, data) != expected) {
        throw std::runtime_error("Invalid duration or result fingerprint");
    }
    const auto index_fingerprint = options.experiment == "locality"
        ? order_hash(data.order, options.events) : std::uint64_t{0};
    std::cout << "experiment,layout,mode,events,passes,elapsed_ns,fingerprint,index_hash\n"
              << options.experiment << ',' << options.layout << ',' << options.mode << ','
              << options.events << ',' << options.passes << ',' << elapsed << ','
              << expected << ',' << index_fingerprint << '\n';
    return 0;
}
} // namespace

int main(int argc, char** argv) {
    try {
        return run(parse(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "layout_access_branch_benchmark: " << error.what() << '\n';
        return 1;
    }
}
