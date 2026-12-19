#include "cpu_research/layout_parallel_experiment.hpp"

#include <barrier>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <exception>
#include <limits>
#include <mutex>
#include <span>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#if defined(_WIN64)
#include <windows.h>
#elif defined(__linux__) && defined(__x86_64__)
#include <pthread.h>
#include <sched.h>
#else
#error "Parallel workers require x86-64 Linux or Windows."
#endif
#include <emmintrin.h>

namespace cpu_research::experimental {
namespace {

void check_shapes(std::span<const TariffInput> aos, const SoAInputs& soa,
                  std::span<std::int64_t> output) {
    const auto count = aos.size();
    if (soa.quantities.size() != count ||
        soa.unit_prices_minor.size() != count ||
        soa.fixed_fees_minor.size() != count ||
        output.size() != count) {
        throw std::invalid_argument("CP-1 parallel input/output sizes differ");
    }
}

// Stage 13.1 SIMD fast path reproduced for NON-OWNING SoA slices.
// The stage 13.1 SoAInputs contains owning vectors and cannot represent a
// zero-copy subrange. No input conversion or per-thread copy is performed.
[[nodiscard]] bool fast_pair(std::int64_t q0, std::int64_t p0, std::int64_t f0,
                             std::int64_t q1, std::int64_t p1, std::int64_t f1) {
    constexpr auto max_factor = static_cast<std::uint64_t>(
        std::numeric_limits<std::int32_t>::max());
    const auto combined = static_cast<std::uint64_t>(q0) |
                          static_cast<std::uint64_t>(p0) |
                          static_cast<std::uint64_t>(q1) |
                          static_cast<std::uint64_t>(p1);
    return combined <= max_factor && f0 >= 0 && f1 >= 0;
}

[[nodiscard]] bool try_simd_pair(__m128i quantities, __m128i prices,
                                 __m128i fees, std::int64_t* out) {
    const __m128i products = _mm_mul_epu32(quantities, prices);
    const __m128i sums = _mm_add_epi64(products, fees);
    if (_mm_movemask_pd(_mm_castsi128_pd(sums)) != 0) {
        return false;
    }
    _mm_storeu_si128(reinterpret_cast<__m128i_u*>(out), sums);
    return true;
}

void calculate_soa_slice(const SoAInputs& soa, std::span<std::int64_t> output,
                         ParallelKernel kernel, WorkRange range) {
    const auto* const q = soa.quantities.data();
    const auto* const p = soa.unit_prices_minor.data();
    const auto* const f = soa.fixed_fees_minor.data();
    std::size_t i = range.begin;
    if (kernel == ParallelKernel::simd) {
        for (; range.end - i >= 2; i += 2) {
            if (fast_pair(q[i], p[i], f[i], q[i+1], p[i+1], f[i+1])) {
                const __m128i qv = _mm_loadu_si128(
                    reinterpret_cast<const __m128i_u*>(q + i));
                const __m128i pv = _mm_loadu_si128(
                    reinterpret_cast<const __m128i_u*>(p + i));
                const __m128i fv = _mm_loadu_si128(
                    reinterpret_cast<const __m128i_u*>(f + i));
                if (try_simd_pair(qv, pv, fv, output.data() + i)) {
                    continue;
                }
            }
            output[i] = calculate_charge_checked_opt(q[i], p[i], f[i]);
            output[i + 1] = calculate_charge_checked_opt(q[i + 1], p[i + 1], f[i + 1]);
        }
    }
    for (; i < range.end; ++i) {
        output[i] = calculate_charge_checked_opt(q[i], p[i], f[i]);
    }
}

#ifdef _WIN64
constexpr int cpu_capacity = std::numeric_limits<DWORD_PTR>::digits;

void pin_and_check_thread(int logical_cpu) {
    // IDs are local to the current Windows processor group.
    const auto mask = DWORD_PTR{1} << logical_cpu;
    GROUP_AFFINITY observed{};
    const auto thread = GetCurrentThread();
    if (!SetThreadAffinityMask(thread, mask) ||
        !GetThreadGroupAffinity(thread, &observed) || observed.Mask != mask) {
        throw std::runtime_error("Failed to pin or verify Windows worker");
    }
}
#else
constexpr int cpu_capacity = CPU_SETSIZE;

void pin_and_check_thread(int logical_cpu) {
    if (logical_cpu < 0 || logical_cpu >= CPU_SETSIZE) {
        throw std::invalid_argument("Logical CPU outside cpu_set_t capacity");
    }
    cpu_set_t mask;
    CPU_ZERO(&mask);
    CPU_SET(logical_cpu, &mask);
    const int set_rc = pthread_setaffinity_np(pthread_self(), sizeof(mask), &mask);
    if (set_rc != 0) {
        throw std::runtime_error("pthread_setaffinity_np(CPU=" +
                                 std::to_string(logical_cpu) + "): " +
                                 std::strerror(set_rc));
    }
    cpu_set_t observed;
    CPU_ZERO(&observed);
    const int get_rc = pthread_getaffinity_np(pthread_self(), sizeof(observed),
                                              &observed);
    if (get_rc != 0 || !CPU_ISSET(logical_cpu, &observed) ||
        CPU_COUNT(&observed) != 1) {
        throw std::runtime_error("Failed to verify worker CPU affinity");
    }
}

#endif

} // namespace

std::vector<WorkRange> split_aligned_ranges(std::size_t count,
                                            std::size_t workers) {
    if (workers == 0 || workers > 256) {
        throw std::invalid_argument("Worker count outside 1..256");
    }
    std::vector<WorkRange> result;
    result.reserve(workers);
    std::size_t start = 0;
    for (std::size_t worker = 0; worker < workers; ++worker) {
        std::size_t end = count;
        if (worker + 1 != workers) {
            // Avoid count*worker overflow and align boundaries to 64 B.
            const std::size_t whole_lines = count / 8;
            const std::size_t quotient = whole_lines / workers;
            const std::size_t remainder = whole_lines % workers;
            const std::size_t next = worker + 1;
            end = (quotient * next + (remainder * next) / workers) * 8;
        }
        if (end < start || end > count) {
            throw std::logic_error("Invalid aligned partition");
        }
        result.push_back({start, end});
        start = end;
    }
    return result;
}

void calculate_parallel_range(std::span<const TariffInput> aos,
                              const SoAInputs& soa,
                              std::span<std::int64_t> output,
                              ParallelLayout layout,
                              ParallelKernel kernel,
                              WorkRange range) {
    if (range.begin > range.end || range.end > output.size()) {
        throw std::out_of_range("Invalid worker range");
    }
    if (layout == ParallelLayout::aos) {
        const auto input = aos.subspan(range.begin, range.end - range.begin);
        const auto result = output.subspan(range.begin, range.end - range.begin);
        if (kernel == ParallelKernel::scalar_opt) {
            calculate_aos_scalar_opt(input, result);
        } else {
            calculate_aos_simd(input, result);
        }
    } else {
        calculate_soa_slice(soa, output, kernel, range);
    }
}

ParallelMeasurement measure_parallel(std::span<const TariffInput> aos,
                                     const SoAInputs& soa,
                                     std::span<std::int64_t> output,
                                     ParallelLayout layout,
                                     ParallelKernel kernel,
                                     std::span<const int> logical_cpus,
                                     std::size_t passes,
                                     bool pin_threads) {
    check_shapes(aos, soa, output);
    if (passes == 0 || passes > 100'000) {
        throw std::invalid_argument("Passes must be in 1..100000");
    }
    if (logical_cpus.empty() || logical_cpus.size() > 4) {
        throw std::invalid_argument("Stage 14 accepts 1..4 workers");
    }
    for (std::size_t i = 0; i < logical_cpus.size(); ++i) {
        if (logical_cpus[i] < 0 || logical_cpus[i] >= cpu_capacity) {
            throw std::invalid_argument("Invalid logical CPU identifier");
        }
        for (std::size_t j = 0; j < i; ++j) {
            if (logical_cpus[i] == logical_cpus[j]) {
                throw std::invalid_argument("Duplicate logical CPU identifier");
            }
        }
    }
    const std::size_t worker_count = logical_cpus.size();
    const auto ranges = split_aligned_ranges(aos.size(), worker_count);
    std::vector<std::exception_ptr> failures(worker_count);
    std::barrier ready(static_cast<std::ptrdiff_t>(worker_count + 1));
    std::barrier start(static_cast<std::ptrdiff_t>(worker_count + 1));
    std::barrier done(static_cast<std::ptrdiff_t>(worker_count + 1));
    std::vector<std::thread> threads;
    threads.reserve(worker_count);
    for (std::size_t idx = 0; idx < worker_count; ++idx) {
        try {
            threads.emplace_back([&, idx] {
                try {
                    if (pin_threads) {
                        pin_and_check_thread(logical_cpus[idx]);
                    }
                    calculate_parallel_range(aos, soa, output, layout, kernel,
                                             ranges[idx]); // untimed warmup
                } catch (...) {
                    failures[idx] = std::current_exception();
                }
                ready.arrive_and_wait();
                start.arrive_and_wait();
                if (!failures[idx]) {
                    try {
                        for (std::size_t pass = 0; pass < passes; ++pass) {
                            calculate_parallel_range(aos, soa, output, layout, kernel,
                                                     ranges[idx]);
                        }
                    } catch (...) {
                        failures[idx] = std::current_exception();
                    }
                }
                done.arrive_and_wait();
            });
        } catch (...) {
            // Release already-created workers from their barriers before
            // propagating a thread creation error, so they can be joined.
            for (std::size_t missing = idx; missing < worker_count; ++missing) {
                ready.arrive_and_drop();
                start.arrive_and_drop();
                done.arrive_and_drop();
            }
            ready.arrive_and_wait();
            start.arrive_and_wait();
            done.arrive_and_wait();
            for (auto& t : threads) t.join();
            throw;
        }
    }
    ready.arrive_and_wait();  // all workers pinned and warmed (outside timing)
    const auto t0 = std::chrono::steady_clock::now();
    start.arrive_and_wait();
    done.arrive_and_wait();
    const auto t1 = std::chrono::steady_clock::now();
    for (auto& t : threads) t.join();
    for (const auto& error : failures) {
        // Ranges are ordered. The first failing worker contains the lowest
        // failing index, preserving the reference's first-error priority.
        if (error) std::rethrow_exception(error);
    }
    const auto nanos = std::chrono::duration_cast<std::chrono::nanoseconds>(
        t1 - t0).count();
    if (nanos <= 0) {
        throw std::runtime_error("Nonpositive measurement duration");
    }
    return {nanos, worker_count, pin_threads};
}

} // namespace cpu_research::experimental
