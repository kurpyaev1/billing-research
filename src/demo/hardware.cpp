#include "hardware.hpp"

#include "cpu_research/tariff.hpp"

#include <algorithm>
#include <array>
#include <cpuid.h>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#ifdef _WIN64
#include <windows.h>
#else
#include <fstream>
#include <sched.h>
#endif

namespace demo {
namespace {

constexpr std::array names{"L1 данных", "L1 инструкций", "L2", "L3"};

std::string brand() {
    if (__get_cpuid_max(0x80000000, nullptr) < 0x80000004) return {};
    char text[49]{};
    for (unsigned i = 0; i < 3; ++i) {
        unsigned regs[4];
        __cpuid(0x80000002 + i, regs[0], regs[1], regs[2], regs[3]);
        std::memcpy(text + i * 16, regs, 16);
    }
    std::string model(text);
    model.erase(0, model.find_first_not_of(' '));
    model.erase(model.find_last_not_of(' ') + 1);
    return model;
}

void cache_info(Hardware& h, unsigned level, bool instructions,
                std::size_t size, std::size_t line) {
    if (level == 0 || level > 3 || (level > 1 && instructions)) return;
    h.cache[level == 1 ? (instructions ? 1 : 0) : level] = size;
    if (level == 1 && !instructions) h.line = line;
}

#ifdef _WIN64
void inspect_os(Hardware& h) {
    DWORD_PTR allowed{}, system{};
    if (!GetProcessAffinityMask(GetCurrentProcess(), &allowed, &system) || !allowed) return;
    for (unsigned i = 0; i < sizeof(allowed) * 8; ++i) {
        if (allowed & (DWORD_PTR{1} << i)) h.cpus.push_back(static_cast<int>(i));
    }

    DWORD bytes{};
    GetLogicalProcessorInformation(nullptr, &bytes);
    if (!bytes) return;
    using Entry = SYSTEM_LOGICAL_PROCESSOR_INFORMATION;
    std::vector<Entry> info(bytes / sizeof(Entry));
    if (!GetLogicalProcessorInformation(info.data(), &bytes)) return;
    const auto first = DWORD_PTR{1} << h.cpus.front();
    for (const auto& entry : info) {
        const auto mask = entry.ProcessorMask & allowed;
        if (!mask) continue;
        if (entry.Relationship == RelationProcessorCore) {
            ++h.cores;
            if (!(mask & first) && h.second_cpu < 0) {
                h.second_cpu = __builtin_ctzll(mask);
            }
        } else if (entry.Relationship == RelationCache && (mask & first)) {
            const auto& c = entry.Cache;
            if (c.Type == CacheData || c.Type == CacheUnified || c.Type == CacheInstruction) {
                cache_info(h, c.Level, c.Type == CacheInstruction, c.Size, c.LineSize);
            }
        }
    }
}
#else
void inspect_os(Hardware& h) {
    cpu_set_t allowed;
    if (sched_getaffinity(0, sizeof(allowed), &allowed) != 0) return;
    for (int i = 0; i < CPU_SETSIZE; ++i) {
        if (CPU_ISSET(i, &allowed)) h.cpus.push_back(i);
    }
    if (h.cpus.empty()) return;

    std::map<int, std::pair<int, int>> topology;
    int cpu = -1, socket = -1, core = -1;
    std::ifstream proc("/proc/cpuinfo");
    for (std::string line; std::getline(proc, line);) {
        const auto pos = line.find(':');
        if (pos == std::string::npos) continue;
        std::istringstream value(line.substr(pos + 1));
        if (line.starts_with("processor")) {
            socket = core = -1;
            value >> cpu;
        } else if (line.starts_with("physical id")) {
            value >> socket;
        } else if (line.starts_with("core id")) {
            value >> core;
        }
        if (cpu >= 0 && socket >= 0 && core >= 0) topology[cpu] = {socket, core};
    }
    std::set<std::pair<int, int>> cores;
    for (int id : h.cpus) {
        if (!topology.contains(id)) continue;
        cores.insert(topology.at(id));
        if (h.second_cpu < 0 && topology.contains(h.cpus.front()) &&
            topology.at(id) != topology.at(h.cpus.front())) h.second_cpu = id;
    }
    if (std::all_of(h.cpus.begin(), h.cpus.end(), [&](int id) { return topology.contains(id); })) {
        h.cores = cores.size();
    }

    const auto root = "/sys/devices/system/cpu/cpu" + std::to_string(h.cpus.front()) + "/cache/index";
    for (int i = 0; i < 16; ++i) {
        const auto dir = root + std::to_string(i) + "/";
        std::string type;
        unsigned level{};
        std::size_t size{}, line{};
        char unit{};
        if (!(std::ifstream(dir + "level") >> level) ||
            !(std::ifstream(dir + "type") >> type) ||
            !(std::ifstream(dir + "size") >> size >> unit)) continue;
        if (unit != 'K' && unit != 'M') continue;
        std::ifstream(dir + "coherency_line_size") >> line;
        cache_info(h, level, type == "Instruction", size * (unit == 'K' ? 1024 : 1048576), line);
    }
}
#endif

// Some guests expose CPU instructions but hide OS cache information.
void cache_from_cpuid(Hardware& h) {
    unsigned leaf = 4;
    if (__get_cpuid_max(0x80000000, nullptr) >= 0x8000001d) leaf = 0x8000001d;
    else if (__get_cpuid_max(0, nullptr) < 4) return;
    for (unsigned i = 0; i < 16; ++i) {
        unsigned a, b, c, d;
        __cpuid_count(leaf, i, a, b, c, d);
        const auto type = a & 31;
        if (type == 0) break;
        const std::size_t line = (b & 4095) + 1;
        const auto size = line * (((b >> 12) & 1023) + 1) * ((b >> 22) + 1) * (1ULL + c);
        cache_info(h, (a >> 5) & 7, type == 2, size, line);
    }
}

std::string capacity(std::size_t bytes) {
    if (!bytes) return "нет данных";
    if (bytes % 1048576 == 0) return std::to_string(bytes / 1048576) + " МиБ";
    if (bytes % 1024 == 0) return std::to_string(bytes / 1024) + " КиБ";
    return std::to_string(bytes) + " байт";
}

}  // namespace

const Hardware& hardware() {
    static const Hardware detected = [] {
        Hardware h;
        h.model = brand();
        inspect_os(h);
        if (std::all_of(h.cache.begin(), h.cache.end(), [](auto n) { return n == 0; })) {
            cache_from_cpuid(h);
        }
        return h;
    }();
    return detected;
}

void show_hardware() {
    const auto& h = hardware();
#ifdef _WIN64
    std::cout << "\nWindows x86-64, текущая группа процессоров";
#else
    std::cout << "\nLinux x86-64";
#endif
    unsigned a, b, c, d;
    const bool sse2 = __get_cpuid(1, &a, &b, &c, &d) && (d & bit_SSE2);
    std::cout << "\nПроцессор — " << (h.model.empty() ? "нет данных" : h.model)
              << "\nПоддержка SSE2 — " << (sse2 ? "да" : "не подтверждена")
              << "\nДоступно физических ядер — " << (h.cores ? std::to_string(h.cores) : "нет данных")
              << "\nДоступно логических процессоров — "
              << (h.cpus.empty() ? "нет данных" : std::to_string(h.cpus.size()))
              << "\nКэш-память (по одному экземпляру каждого уровня)\n";
    for (std::size_t i = 0; i < names.size(); ++i) {
        std::cout << "  " << names[i] << " — " << capacity(h.cache[i]) << '\n';
    }
    std::cout << "Строка кэша L1 данных — " << capacity(h.line) << '\n';
}

void show_working_set(std::size_t count, bool indexed) {
    const auto input = count * sizeof(cpu_research::TariffInput);
    const auto output = count * sizeof(std::int64_t);
    const auto indices = indexed ? count * sizeof(std::uint32_t) : 0;
    const auto total = input + output + indices;
    std::cout << "\nРабочий набор одного прохода\n"
              << "  Вход — " << input << " байт, результат — " << output << " байт";
    if (indexed) std::cout << ", индексы — " << indices << " байт";
    std::cout << "\n  Всего — " << total << " байт (" << total / count << " байт на запись).\n";
    for (int i : {0, 2, 3}) {
        const auto limit = hardware().cache[i];
        std::cout << "  " << names[i] << " — " << capacity(limit);
        if (limit) std::cout << (total > limit ? ", набор больше ёмкости" : ", набор не превышает ёмкость");
        std::cout << '\n';
    }
    std::cout << "Сравнение объёмов не определяет число промахов кэша.\n";
}

}  // namespace demo
