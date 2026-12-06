// CP-1 stage 13. Synthetic SIMD-positive controls only.
// These kernels use unsigned modular arithmetic and are NOT tariff calculations.
#include <cstddef>
#include <cstdint>

#if defined(__GNUC__) || defined(__clang__)
#define CP1_SIMD_NOINLINE __attribute__((noinline, used))
#else
#define CP1_SIMD_NOINLINE
#endif

// uint64_t addition wraps modulo 2^64. SSE2/AVX can vectorize this operation.
extern "C" CP1_SIMD_NOINLINE void cp1_probe_add_u64(
    const std::uint64_t* __restrict lhs,
    const std::uint64_t* __restrict rhs,
    std::uint64_t* __restrict result,
    std::size_t count) {
    for (std::size_t i = 0; i < count; ++i) {
        result[i] = lhs[i] + rhs[i];
    }
}

// uint32_t multiply-add wraps modulo 2^32. SSE4.1 is present on Ivy Bridge.
extern "C" CP1_SIMD_NOINLINE void cp1_probe_muladd_u32(
    const std::uint32_t* __restrict lhs,
    const std::uint32_t* __restrict rhs,
    const std::uint32_t* __restrict fee,
    std::uint32_t* __restrict result,
    std::size_t count) {
    for (std::size_t i = 0; i < count; ++i) {
        result[i] = lhs[i] * rhs[i] + fee[i];
    }
}
