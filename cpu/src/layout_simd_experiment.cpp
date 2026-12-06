#include "cpu_research/layout_simd_experiment.hpp"

#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>

#if !defined(__x86_64__) && !defined(_M_X64)
#error "CP-1 stage 13.1 SIMD experiment requires an x86-64 CPU."
#endif

#include <emmintrin.h>  // SSE2: __m128i, _mm_mul_epu32, _mm_add_epi64.

namespace cpu_research::experimental {
namespace {

void validate_aos(std::span<const TariffInput> input,
                  std::span<std::int64_t> output) {
    if (input.size() != output.size()) {
        throw std::invalid_argument("AoS output length differs from input length");
    }
}

std::size_t validate_soa(const SoAInputs& input,
                         std::span<std::int64_t> output) {
    const auto count = input.quantities.size();
    if (input.unit_prices_minor.size() != count ||
        input.fixed_fees_minor.size() != count || output.size() != count) {
        throw std::invalid_argument("SoA column and output lengths differ");
    }
    return count;
}

// Fast-path precondition for SSE2 PMULUDQ: two nonnegative 31-bit factors
// per lane; and a nonnegative int64 fixed fee. Each product is < 2^62,
// each total is < 2^64, so the high bit of the 64-bit sum detects any
// signed int64 addition overflow without losing a carry through 2^64.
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

// The multiplication consumes doublewords 0 and 2, producing two 64-bit
// products. Packed 64-bit addition applies fixed fees to both lanes.
// Returns false if either result exceeds signed int64 max.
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

// When a pair is outside the fast path (including an actual overflow),
// calculate each entry in source order. This exactly preserves the first
// failing entry, its exception type/message and already-written prefix.
void scalar_pair(std::int64_t q0, std::int64_t p0, std::int64_t f0,
                 std::int64_t q1, std::int64_t p1, std::int64_t f1,
                 std::int64_t* out) {
    out[0] = calculate_charge_checked_opt(q0, p0, f0);
    out[1] = calculate_charge_checked_opt(q1, p1, f1);
}

} // namespace

void calculate_aos_scalar_opt(std::span<const TariffInput> input,
                              std::span<std::int64_t> output) {
    validate_aos(input, output);
    for (std::size_t i = 0; i < input.size(); ++i) {
        const auto& row = input[i];
        output[i] = calculate_charge_checked_opt(row.quantity,
                                                 row.unit_price_minor,
                                                 row.fixed_fee_minor);
    }
}

void calculate_soa_scalar_opt(const SoAInputs& input,
                              std::span<std::int64_t> output) {
    const auto count = validate_soa(input, output);
    for (std::size_t i = 0; i < count; ++i) {
        output[i] = calculate_charge_checked_opt(input.quantities[i],
                                                 input.unit_prices_minor[i],
                                                 input.fixed_fees_minor[i]);
    }
}

void calculate_aos_simd(std::span<const TariffInput> input,
                        std::span<std::int64_t> output) {
    validate_aos(input, output);
    std::size_t i = 0;
    for (; i + 1 < input.size(); i += 2) {
        const auto& a = input[i];
        const auto& b = input[i + 1];
        if (fast_pair(a.quantity, a.unit_price_minor, a.fixed_fee_minor,
                      b.quantity, b.unit_price_minor, b.fixed_fee_minor)) {
            // High 64-bit lane is b; low lane is a.
            const __m128i q = _mm_set_epi64x(b.quantity, a.quantity);
            const __m128i p = _mm_set_epi64x(b.unit_price_minor, a.unit_price_minor);
            const __m128i f = _mm_set_epi64x(b.fixed_fee_minor, a.fixed_fee_minor);
            if (try_simd_pair(q, p, f, output.data() + i)) {
                continue;
            }
        }
        scalar_pair(a.quantity, a.unit_price_minor, a.fixed_fee_minor,
                    b.quantity, b.unit_price_minor, b.fixed_fee_minor,
                    output.data() + i);
    }
    if (i < input.size()) {
        const auto& last = input[i];
        output[i] = calculate_charge_checked_opt(last.quantity,
                                                 last.unit_price_minor,
                                                 last.fixed_fee_minor);
    }
}

void calculate_soa_simd(const SoAInputs& input,
                        std::span<std::int64_t> output) {
    const auto count = validate_soa(input, output);
    const auto* q = input.quantities.data();
    const auto* p = input.unit_prices_minor.data();
    const auto* f = input.fixed_fees_minor.data();
    std::size_t i = 0;
    for (; i + 1 < count; i += 2) {
        if (fast_pair(q[i], p[i], f[i], q[i+1], p[i+1], f[i+1])) {
            // Unaligned contiguous loads: two 64-bit values per column.
            const __m128i qv = _mm_loadu_si128(reinterpret_cast<const __m128i_u*>(q + i));
            const __m128i pv = _mm_loadu_si128(reinterpret_cast<const __m128i_u*>(p + i));
            const __m128i fv = _mm_loadu_si128(reinterpret_cast<const __m128i_u*>(f + i));
            if (try_simd_pair(qv, pv, fv, output.data() + i)) {
                continue;
            }
        }
        scalar_pair(q[i], p[i], f[i], q[i+1], p[i+1], f[i+1], output.data() + i);
    }
    if (i < count) {
        output[i] = calculate_charge_checked_opt(q[i], p[i], f[i]);
    }
}

} // namespace cpu_research::experimental
