#include "cpu_research/layout_call_experiment.hpp"

#include <array>
#include <charconv>
#include <chrono>
#include <cerrno>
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
#include <utility>
#include <vector>

#if defined(__linux__)
#include <fcntl.h>
#include <poll.h>
#include <unistd.h>
#endif

namespace {

using cpu_research::TariffInput;
using clock_type = std::chrono::steady_clock;

struct Options {
    std::string variant;
    std::size_t events{1'000'000};
    std::size_t passes{100};
    std::string perf_control;
    std::string perf_ack;
};

std::size_t positive_integer(std::string_view text) {
    std::size_t value{};
    const auto [end, error] =
        std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size() || value == 0) {
        throw std::invalid_argument("Option requires a positive integer");
    }
    return value;
}

Options parse_options(int argc, char** argv) {
    Options options;
    bool variant_seen = false;
    bool events_seen = false;
    bool passes_seen = false;
    bool control_seen = false;
    bool ack_seen = false;

    for (int i = 1; i < argc; i += 2) {
        if (i + 1 >= argc) {
            throw std::invalid_argument("Expected a value after each option");
        }
        const std::string_view flag{argv[i]};
        const std::string_view value{argv[i + 1]};
        if (flag == "--variant" && !variant_seen) {
            options.variant = value;
            variant_seen = true;
        } else if (flag == "--events" && !events_seen) {
            options.events = positive_integer(value);
            events_seen = true;
        } else if (flag == "--passes" && !passes_seen) {
            options.passes = positive_integer(value);
            passes_seen = true;
        } else if (flag == "--perf-control" && !control_seen) {
            options.perf_control = value;
            control_seen = true;
        } else if (flag == "--perf-ack" && !ack_seen) {
            options.perf_ack = value;
            ack_seen = true;
        } else {
            throw std::invalid_argument("Unknown or duplicate option");
        }
    }

    if (!variant_seen || (options.variant != "aos_values" &&
                          options.variant != "soa_values")) {
        throw std::invalid_argument("--variant must be aos_values or soa_values");
    }
    if (options.events < 256 || options.events > 10'000'000 ||
        options.passes > 100'000) {
        throw std::invalid_argument("Allowed: events 256..10000000, passes 1..100000");
    }
    if (control_seen != ack_seen ||
        (control_seen && (options.perf_control.empty() || options.perf_ack.empty()))) {
        throw std::invalid_argument("Both --perf-control and --perf-ack are required");
    }
    if (options.events > std::numeric_limits<std::size_t>::max() / options.passes) {
        throw std::invalid_argument("Total event count exceeds size_t");
    }
    return options;
}

std::vector<TariffInput> make_data(std::size_t count) {
    // Keep the deterministic input generator unchanged from stages 08-09.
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

// Linux perf --control=fifo:ctl,ack. Mac mini's perf 6.12 sends five
// acknowledgment bytes: 'a', 'c', 'k', '\n', '\0'. Read may be fragmented.
class PerfGate {
public:
    PerfGate(const std::string& control_path, const std::string& ack_path) {
#if defined(__linux__)
        control_fd_ = ::open(control_path.c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
        if (control_fd_ < 0) {
            throw std::runtime_error("Cannot open perf control FIFO: " +
                                     std::string(std::strerror(errno)));
        }
        ack_fd_ = ::open(ack_path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (ack_fd_ < 0) {
            const auto reason = std::string(std::strerror(errno));
            ::close(control_fd_);
            control_fd_ = -1;
            throw std::runtime_error("Cannot open perf acknowledgment FIFO: " + reason);
        }
#else
        (void)control_path;
        (void)ack_path;
        throw std::runtime_error("perf FIFO is supported only on Linux");
#endif
    }

    ~PerfGate() {
#if defined(__linux__)
        if (ack_fd_ >= 0) {
            ::close(ack_fd_);
        }
        if (control_fd_ >= 0) {
            ::close(control_fd_);
        }
#endif
    }

    PerfGate(const PerfGate&) = delete;
    PerfGate& operator=(const PerfGate&) = delete;

    void enable() { send_and_wait("enable\n"); }
    void disable() { send_and_wait("disable\n"); }

private:
    void send_and_wait(const char* command) {
#if defined(__linux__)
        const auto size = std::strlen(command);
        ssize_t written;
        do {
            written = ::write(control_fd_, command, size);
        } while (written < 0 && errno == EINTR);
        if (written != static_cast<ssize_t>(size)) {
            throw std::runtime_error("Unable to send perf control command");
        }

        constexpr char expected[] = "ack\n";
        std::array<char, sizeof(expected)> received{};
        std::size_t offset = 0;
        while (offset != received.size()) {
            struct pollfd descriptor{ack_fd_, POLLIN, 0};
            int ready;
            do {
                ready = ::poll(&descriptor, 1, 10000);
            } while (ready < 0 && errno == EINTR);
            if (ready <= 0 || (descriptor.revents & POLLIN) == 0) {
                throw std::runtime_error("Timeout or error waiting for perf acknowledgment");
            }
            const auto read_count = ::read(ack_fd_, received.data() + offset,
                                           received.size() - offset);
            if (read_count < 0 && (errno == EINTR || errno == EAGAIN)) {
                continue;
            }
            if (read_count <= 0) {
                throw std::runtime_error("Cannot read perf acknowledgment");
            }
            offset += static_cast<std::size_t>(read_count);
        }
        if (std::memcmp(received.data(), expected, received.size()) != 0) {
            throw std::runtime_error("Unexpected perf acknowledgment");
        }
#else
        (void)command;
        throw std::runtime_error("perf FIFO is supported only on Linux");
#endif
    }

#if defined(__linux__)
    int control_fd_{-1};
    int ack_fd_{-1};
#endif
};

int run(const Options& options) {
    // CP-1 stage 10: vary the active working-set size, not the financial rules.
    // Reference, data conversion, output allocation and both warmups remain
    // outside the perf-enabled interval. Both variants use the SAME fields ABI.
    const auto rows = make_data(options.events);
    const auto columns = cpu_research::make_soa(rows);
    std::vector<std::int64_t> expected(options.events);
    std::vector<std::int64_t> aos_output(options.events);
    std::vector<std::int64_t> soa_output(options.events);

    cpu_research::calculate_aos(rows, expected);
    const auto expected_hash = fingerprint(expected);
    for (int warmup = 0; warmup < 2; ++warmup) {
        cpu_research::experimental::calculate_aos_fields(rows, aos_output);
        cpu_research::experimental::calculate_soa_fields(columns, soa_output);
    }
    if (aos_output != expected || soa_output != expected) {
        throw std::runtime_error("Warmup results do not match reference");
    }

    // Opening both FIFOs happens before enabling counters.
    std::unique_ptr<PerfGate> gate;
    if (!options.perf_control.empty()) {
        gate = std::make_unique<PerfGate>(options.perf_control, options.perf_ack);
        gate->enable();
    }

    const auto begin = clock_type::now();
    for (std::size_t pass = 0; pass < options.passes; ++pass) {
        if (options.variant == "aos_values") {
            cpu_research::experimental::calculate_aos_fields(rows, aos_output);
        } else {
            cpu_research::experimental::calculate_soa_fields(columns, soa_output);
        }
    }
    const auto finish = clock_type::now();
    if (gate) {
        gate->disable();
    }

    const auto elapsed_ns =
        std::chrono::duration_cast<std::chrono::nanoseconds>(finish - begin).count();
    if (elapsed_ns <= 0) {
        throw std::runtime_error("Elapsed time is below clock resolution");
    }
    const auto& output = options.variant == "aos_values" ? aos_output : soa_output;
    if (output != expected || fingerprint(output) != expected_hash) {
        throw std::runtime_error("Profile result does not match reference");
    }

    std::cout << "variant,events,passes,elapsed_ns,fingerprint\n";
    std::cout << options.variant << ',' << options.events << ',' << options.passes
              << ',' << elapsed_ns << ',' << expected_hash << '\n';
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        return run(parse_options(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "layout_cache_sweep_benchmark: " << error.what() << '\n';
        return 1;
    }
}
