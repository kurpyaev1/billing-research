// CP-1 stage 13. Verifies diagnostic controls, not the tariff calculation.
#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <vector>

extern "C" void cp1_probe_add_u64(const std::uint64_t*, const std::uint64_t*,
                                     std::uint64_t*, std::size_t);
extern "C" void cp1_probe_muladd_u32(const std::uint32_t*, const std::uint32_t*,
                                        const std::uint32_t*, std::uint32_t*, std::size_t);

int main() {
    constexpr std::array<std::size_t, 9> sizes{0, 1, 2, 3, 4, 7, 8, 17, 1031};
    for (auto size : sizes) {
        std::vector<std::uint64_t> a64(size), b64(size), got64(size, 0);
        std::vector<std::uint32_t> a32(size), b32(size), fee32(size), got32(size, 0);
        for (std::size_t i = 0; i < size; ++i) {
            a64[i] = UINT64_MAX - static_cast<std::uint64_t>(i);
            b64[i] = 3 + static_cast<std::uint64_t>(i * 13);
            a32[i] = UINT32_MAX - static_cast<std::uint32_t>(i);
            b32[i] = 3 + static_cast<std::uint32_t>(i * 17);
            fee32[i] = static_cast<std::uint32_t>(i * 37 + 5);
        }
        cp1_probe_add_u64(a64.data(), b64.data(), got64.data(), size);
        cp1_probe_muladd_u32(a32.data(), b32.data(), fee32.data(), got32.data(), size);
        for (std::size_t i = 0; i < size; ++i) {
            if (got64[i] != a64[i] + b64[i] ||
                got32[i] != a32[i] * b32[i] + fee32[i]) {
                std::cerr << "CP1 SIMD probe mismatch at size=" << size
                          << " index=" << i << '\n';
                return 1;
            }
        }
    }
    std::cout << "CP1 SIMD positive controls: PASS\n";
    return 0;
}
