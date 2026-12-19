#pragma once

#include <array>
#include <cstddef>
#include <string>
#include <vector>

namespace demo {

struct Hardware {
    std::string model;
    std::vector<int> cpus;
    std::size_t cores{};
    int second_cpu{-1};
    // One instance per level for a representative CPU, never the sum over cores.
    // Zero denotes an unknown or unreported size.
    std::array<std::size_t, 4> cache{};  // L1d, L1i, L2, L3
    std::size_t line{};
};

const Hardware& hardware();
void show_hardware();
void show_working_set(std::size_t count, bool indexed);

}  // namespace demo
