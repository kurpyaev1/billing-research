#include "cpu_research/layout.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#if defined(__linux__)
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <poll.h>
#include <unistd.h>
#endif

namespace
{

    using cpu_research::TariffInput;
    using clock_type = std::chrono::steady_clock;

    std::size_t parse_positive(const char *arg)
    {
        const std::string_view text(arg);
        std::size_t value = 0;
        const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
        if (error != std::errc{} || end != text.data() + text.size() || value == 0)
        {
            throw std::invalid_argument("Arguments must be positive integers");
        }
        return value;
    }

    std::vector<TariffInput> make_data(std::size_t count)
    {
        std::vector<TariffInput> rows(count);
        for (std::size_t i = 0; i < count; ++i)
        {
            rows[i] = {
                static_cast<std::int64_t>(i % 23),
                static_cast<std::int64_t>(50 + (i * 17) % 10000),
                static_cast<std::int64_t>((i % 11) * 13)};
        }
        return rows;
    }

    // Modulo 2^64 is intentional here: this is only a reproducible fingerprint.
    std::uint64_t fingerprint(const std::vector<std::int64_t> &output)
    {
        std::uint64_t hash = 14695981039346656037ULL;
        for (const auto item : output)
        {
            hash = (hash ^ static_cast<std::uint64_t>(item)) * 1099511628211ULL;
        }
        return hash;
    }

    // The old two-layout CSV benchmark is deliberately unchanged.
    // Its output format is consumed by stage 04/05/06 CMake and Python scripts.
    int run_legacy_benchmark(int argc, char **argv)
    {
        if (argc > 3)
        {
            throw std::invalid_argument("Usage: layout_benchmark [events=1000000] [trials=7]");
        }
        const auto count = argc > 1 ? parse_positive(argv[1]) : std::size_t{1'000'000};
        const auto trials = argc > 2 ? parse_positive(argv[2]) : std::size_t{7};
        if (count < 10'000 || count > 10'000'000 || trials > 100)
        {
            throw std::invalid_argument("Allowed: 10000..10000000 events, 1..100 trials");
        }

        const auto rows = make_data(count);
        const auto columns = cpu_research::make_soa(rows);
        std::vector<std::int64_t> aos_output(count);
        std::vector<std::int64_t> soa_output(count);

        // Prepare memory and warm up both code paths; no setup is timed.
        for (int warmup = 0; warmup < 2; ++warmup)
        {
            cpu_research::calculate_aos(rows, aos_output);
            cpu_research::calculate_soa(columns, soa_output);
        }
        if (aos_output != soa_output)
        {
            throw std::runtime_error("Initial AoS/SoA results differ");
        }
        const auto expected_fingerprint = fingerprint(aos_output);

        std::cout << "layout,events,trial,elapsed_ns,events_per_second,fingerprint\n";
        std::cout << std::fixed << std::setprecision(2);

        const auto measure = [&](bool use_aos, std::size_t trial)
        {
            const auto begin = clock_type::now();
            if (use_aos)
            {
                cpu_research::calculate_aos(rows, aos_output);
            }
            else
            {
                cpu_research::calculate_soa(columns, soa_output);
            }
            const auto finish = clock_type::now();
            const auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                                        finish - begin)
                                        .count();
            if (elapsed_ns <= 0)
            {
                throw std::runtime_error("Elapsed time is below clock resolution");
            }

            const auto &output = use_aos ? aos_output : soa_output;
            const auto checksum = fingerprint(output); // Outside timed section.
            if (checksum != expected_fingerprint)
            {
                throw std::runtime_error("A measured result differs from the initial result");
            }
            const double throughput = 1e9 * static_cast<double>(count) /
                                      static_cast<double>(elapsed_ns);
            std::cout << (use_aos ? "AoS" : "SoA") << ',' << count << ',' << trial
                      << ',' << elapsed_ns << ',' << throughput << ',' << checksum << '\n';
        };

        // Alternate order to reduce systematic first-run advantage.
        for (std::size_t trial = 1; trial <= trials; ++trial)
        {
            const bool aos_first = (trial % 2 != 0);
            measure(aos_first, trial);
            measure(!aos_first, trial);
            if (aos_output != soa_output)
            {
                throw std::runtime_error("AoS and SoA results differ after trial");
            }
        }
        return 0;
    }

    // perf stat --control=fifo:ctl,ack and --delay=-1 can count only the region
    // between its acknowledged "enable" and "disable" commands.
    // The narrow Linux-specific class is local to this diagnostic executable.
    class PerfGate
    {
    public:
        PerfGate(const std::string &control_path, const std::string &ack_path)
        {
#if defined(__linux__)
            control_fd_ = ::open(control_path.c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
            if (control_fd_ < 0)
            {
                throw std::runtime_error("Cannot open perf control FIFO: " +
                                         std::string(std::strerror(errno)));
            }
            ack_fd_ = ::open(ack_path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
            if (ack_fd_ < 0)
            {
                const auto error = std::string(std::strerror(errno));
                ::close(control_fd_);
                control_fd_ = -1;
                throw std::runtime_error("Cannot open perf acknowledgment FIFO: " + error);
            }
#else
            (void)control_path;
            (void)ack_path;
            throw std::runtime_error("perf FIFO control requires Linux");
#endif
        }

        ~PerfGate()
        {
#if defined(__linux__)
            if (ack_fd_ >= 0)
            {
                ::close(ack_fd_);
            }
            if (control_fd_ >= 0)
            {
                ::close(control_fd_);
            }
#endif
        }

        PerfGate(const PerfGate &) = delete;
        PerfGate &operator=(const PerfGate &) = delete;

        void enable() { send_and_wait("enable\n"); }
        void disable() { send_and_wait("disable\n"); }

    private:
        void send_and_wait(const char *command)
        {
#if defined(__linux__)
            const auto length = std::strlen(command);
            const auto written = ::write(control_fd_, command, length);
            if (written != static_cast<ssize_t>(length))
            {
                throw std::runtime_error("Could not send perf control command");
            }
            struct pollfd state{ack_fd_, POLLIN, 0};
            // An unavailable perf process must not hang the research experiment.
            const int poll_result = ::poll(&state, 1, 10000);
            if (poll_result <= 0 || (state.revents & POLLIN) == 0)
            {
                throw std::runtime_error("Timed out waiting for perf acknowledgment");
            }
            char reply[32]{};
            const auto read_count = ::read(ack_fd_, reply, sizeof(reply) - 1);
            if (read_count != static_cast<ssize_t>(sizeof("ack\n")) ||
                std::memcmp(reply, "ack\n", sizeof("ack\n")) != 0)
            {
                throw std::runtime_error("Unexpected perf acknowledgment");
            }
#else
            (void)command;
            throw std::runtime_error("perf FIFO control requires Linux");
#endif
        }

#if defined(__linux__)
        int control_fd_{-1};
        int ack_fd_{-1};
#endif
    };

    struct ProfileOptions
    {
        bool use_aos{false};
        std::size_t events{1'000'000};
        std::size_t passes{100};
        std::string perf_control;
        std::string perf_ack;
    };

    ProfileOptions parse_profile_options(int argc, char **argv)
    {
        ProfileOptions options;
        if (argc < 3 || std::string_view(argv[1]) != "--layout")
        {
            throw std::invalid_argument("Usage: layout_benchmark --layout aos|soa [--events N] "
                                        "[--passes N] [--perf-control FIFO --perf-ack FIFO]");
        }
        const std::string_view layout = argv[2];
        if (layout != "aos" && layout != "soa")
        {
            throw std::invalid_argument("--layout must be aos or soa");
        }
        options.use_aos = layout == "aos";

        bool events_seen = false;
        bool passes_seen = false;
        bool control_seen = false;
        bool ack_seen = false;
        for (int index = 3; index < argc; index += 2)
        {
            if (index + 1 >= argc)
            {
                throw std::invalid_argument("Each profile option requires one value");
            }
            const std::string_view key = argv[index];
            if (key == "--events" && !events_seen)
            {
                options.events = parse_positive(argv[index + 1]);
                events_seen = true;
            }
            else if (key == "--passes" && !passes_seen)
            {
                options.passes = parse_positive(argv[index + 1]);
                passes_seen = true;
            }
            else if (key == "--perf-control" && !control_seen)
            {
                options.perf_control = argv[index + 1];
                control_seen = true;
            }
            else if (key == "--perf-ack" && !ack_seen)
            {
                options.perf_ack = argv[index + 1];
                ack_seen = true;
            }
            else
            {
                throw std::invalid_argument("Unknown or repeated profile option");
            }
        }
        if (options.events < 10'000 || options.events > 10'000'000 || options.passes > 1000)
        {
            throw std::invalid_argument("Allowed: 10000..10000000 events, 1..1000 passes");
        }
        if (control_seen != ack_seen || (control_seen &&
                                         (options.perf_control.empty() || options.perf_ack.empty())))
        {
            throw std::invalid_argument("Both perf FIFOs are required for gated profiling");
        }
        if (options.events > std::numeric_limits<std::size_t>::max() / options.passes)
        {
            throw std::invalid_argument("Total number of processed events overflows size_t");
        }
        return options;
    }

    int run_profile(int argc, char **argv)
    {
        const auto options = parse_profile_options(argc, argv);
        const auto rows = make_data(options.events);
        const auto columns = cpu_research::make_soa(rows);
        std::vector<std::int64_t> aos_output(options.events);
        std::vector<std::int64_t> soa_output(options.events);

        // Identical setup for both modes. All preparation and checks happen with
        // perf counters disabled, before and after the measured passes.
        for (int warmup = 0; warmup < 2; ++warmup)
        {
            cpu_research::calculate_aos(rows, aos_output);
            cpu_research::calculate_soa(columns, soa_output);
        }
        if (aos_output != soa_output)
        {
            throw std::runtime_error("Initial AoS/SoA results differ");
        }
        const auto expected_fingerprint = fingerprint(aos_output);

        std::unique_ptr<PerfGate> gate;
        if (!options.perf_control.empty())
        {
            gate = std::make_unique<PerfGate>(options.perf_control, options.perf_ack);
            gate->enable();
        }
        const auto begin = clock_type::now();
        for (std::size_t pass = 0; pass < options.passes; ++pass)
        {
            if (options.use_aos)
            {
                cpu_research::calculate_aos(rows, aos_output);
            }
            else
            {
                cpu_research::calculate_soa(columns, soa_output);
            }
        }
        const auto finish = clock_type::now();
        if (gate)
        {
            gate->disable();
        }
        const auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                                    finish - begin)
                                    .count();
        if (elapsed_ns <= 0)
        {
            throw std::runtime_error("Profile interval is below clock resolution");
        }
        const auto &output = options.use_aos ? aos_output : soa_output;
        const auto checksum = fingerprint(output);
        if (checksum != expected_fingerprint)
        {
            throw std::runtime_error("Profiled result differs from the reference result");
        }
        std::cout << "layout,events,passes,elapsed_ns,fingerprint\n";
        std::cout << (options.use_aos ? "AoS" : "SoA") << ',' << options.events
                  << ',' << options.passes << ',' << elapsed_ns << ',' << checksum << '\n';
        return 0;
    }

} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc > 1 && std::string_view(argv[1]) == "--layout")
        {
            return run_profile(argc, argv);
        }
        return run_legacy_benchmark(argc, argv);
    }
    catch (const std::exception &error)
    {
        std::cerr << "layout_benchmark: " << error.what() << '\n';
        return 1;
    }
}
