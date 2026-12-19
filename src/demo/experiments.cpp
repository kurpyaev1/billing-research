#include "demo.hpp"
#include "hardware.hpp"

#include "cpu_research/layout_access_branch.hpp"
#include "cpu_research/layout_parallel_experiment.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <span>
#include <stdexcept>
#include <vector>

namespace demo {
namespace {

using cpu_research::TariffInput;
namespace calc = cpu_research::experimental;
using Rows = std::vector<TariffInput>;
using Charges = std::vector<std::int64_t>;
constexpr std::uint64_t seed = 2026;

Rows generate(std::size_t count) {
    Rows rows(count);
    for (std::size_t i = 0; i < count; ++i) {
        const auto n = static_cast<std::int64_t>(i);
        rows[i] = {1 + n % 23, 50 + n * 17 % 10000, n % 11 * 13};
    }
    return rows;
}

Charges reference(const Rows& rows, std::span<const std::uint32_t> order = {}) {
    Charges sums(rows.size());
    for (std::size_t i = 0; i < sums.size(); ++i) {
        sums[i] = cpu_research::calculate_charge(rows[order.empty() ? i : order[i]]);
    }
    return sums;
}

template<class Sequence, class Field>
void preview(std::string_view label, const Sequence& items, Field field) {
    std::cout << label;
    for (std::size_t i = 0; i < std::min<std::size_t>(items.size(), 8); ++i) {
        std::cout << ' ' << field(items[i]);
    }
    std::cout << " …\n";
}

template<class Function>
std::int64_t timed(std::size_t passes, Function execute) {
    using namespace std::chrono;
    const auto start = steady_clock::now();
    for (std::size_t i = 0; i < passes; ++i) execute();
    return duration_cast<nanoseconds>(steady_clock::now() - start).count();
}

// Each callback returns the time of its calculation only. In the parallel
// case measure_parallel owns the timer and excludes thread creation.
template<class Measure>
void compare(std::string_view first, std::string_view second,
             const Charges& expected_a, const Charges& expected_b,
             Measure measure, std::string_view explanation) {
    const auto count = expected_a.size();
    const auto passes = (1000000 + count - 1) / count;
    Charges result(count);
    auto sample = [&](bool variant, std::size_t loops) {
        std::fill(result.begin(), result.end(), -1);
        const auto elapsed = measure(variant, loops, result);
        if (result != (variant ? expected_b : expected_a)) {
            throw std::runtime_error("Начисления расходятся с эталоном. Сравнение остановлено.");
        }
        if (elapsed <= 0) throw std::runtime_error("Не удалось измерить время.");
        return static_cast<double>(elapsed) / (count * loops);
    };
    std::cout << "\nЗаписей в массиве — " << count << ". Проходов за замер — " << passes
              << ".\nПрогрев и пять замеров каждого варианта...\n" << std::flush;
    sample(false, 1);
    sample(true, 1);
    std::array<double, 5> a{}, b{};
    for (std::size_t i = 0; i < a.size(); ++i) {
        const bool reversed = i % 2 != 0;
        (reversed ? b : a)[i] = sample(reversed, passes);
        (reversed ? a : b)[i] = sample(!reversed, passes);
    }
    std::sort(a.begin(), a.end());
    std::sort(b.begin(), b.end());
    std::cout << std::fixed << std::setprecision(3)
              << "Поэлементная сверка с эталоном пройдена.\n"
              << "Время на начисление, нс (медиана и диапазон)\n"
              << "  1. " << first << " — " << a[2] << " [" << a.front() << ", " << a.back() << "]\n"
              << "  2. " << second << " — " << b[2] << " [" << b.front() << ", " << b.back() << "]\n"
              << "Отношение времени второго варианта к первому — " << b[2] / a[2] << ".\n";
    if (a.front() <= b.back() && b.front() <= a.back()) {
        std::cout << "Диапазоны перекрываются. По этой серии трудно судить об устойчивости разницы.\n";
    } else {
        std::cout << "В этой серии меньше времени занял "
                  << (a[2] < b[2] ? "первый" : "второй") << " вариант.\n";
    }
    std::cout << explanation << "\nРезультат зависит от компьютера и текущей нагрузки.\n";
}

void threads(const Rows& rows) {
    std::cout << "\nОдин поток обрабатывает весь массив. Два потока делят его на участки.\n";
    const auto& h = hardware();
    if (h.cpus.size() < 2) {
        std::cout << "Для опыта нужны два доступных логических процессора.\n";
        return;
    }
    const std::array cpus{h.cpus.front(), h.second_cpu >= 0 ? h.second_cpu : h.cpus[1]};
    std::cout << "Логические процессоры " << cpus[0] << " и " << cpus[1] << ". ";
    if (h.second_cpu >= 0) std::cout << "Выбраны разные физические ядра.\n";
    else if (h.cores == 1) std::cout << "Оба потока используют одно физическое ядро.\n";
    else std::cout << "Расположение на физических ядрах неизвестно.\n";
    const auto ranges = calc::split_aligned_ranges(rows.size(), 2);
    std::cout << "При двух потоках первый обрабатывает записи с 1 по " << ranges[0].end
              << ", второй — с " << ranges[1].begin + 1 << " по " << ranges[1].end << ".\n";
    const auto soa = cpu_research::make_soa(rows);
    const auto sums = reference(rows);
    compare("Один поток", "Два потока", sums, sums,
        [&](bool two, std::size_t passes, Charges& out) {
            return calc::measure_parallel(rows, soa, out, calc::ParallelLayout::aos,
                calc::ParallelKernel::scalar_opt, std::span(cpus).first(two ? 2 : 1),
                passes, true).elapsed_ns;
        },
        "На выигрыш влияют общие ресурсы ядра, обмен с памятью и синхронизация потоков.");
}

}  // namespace

void experiment(Topic topic, std::size_t count) {
    show_working_set(count, topic == Topic::locality);
    if (topic == Topic::branch) {
        std::cout << "\nЧитаем массив подряд. В половине записей q = 0, в остальных q = 7.\n"
                     "При q = 0 программа пропускает деление. Изменим порядок значений.\n";
        const auto a = calc::make_branch_inputs(count, calc::BranchPattern::Alternating, seed);
        const auto b = calc::make_branch_inputs(count, calc::BranchPattern::ShuffledHalf, seed);
        const auto quantity = [](const TariffInput& r) { return r.quantity; };
        preview("Значения q при чередовании", a, quantity);
        preview("Значения q после перемешивания", b, quantity);
        compare("Чередование 0 и 7", "Перемешанные значения", reference(a), reference(b),
            [&](bool shuffled, std::size_t passes, Charges& out) {
                const auto& input = shuffled ? b : a;
                return timed(passes, [&] { calc::calculate_aos_fields(input, out); });
            },
            "Регулярную последовательность исходов перехода обычно проще предсказать.\n"
            "Мы измерили время. Для подсчёта ошибок прогноза нужны аппаратные счётчики.");
        return;
    }

    const auto rows = generate(count);
    if (topic == Topic::threads) {
        threads(rows);
        return;
    }
    const auto sums = reference(rows);
    if (topic == Topic::layout) {
        std::cout << "\nОдни и те же поля передаём по значению. Меняем только хранение.\n"
                     "AoS хранит операции целиком, SoA хранит каждый вид полей отдельно.\n";
        const auto soa = cpu_research::make_soa(rows);
        std::cout << "Первые три записи AoS (q, p, f)";
        for (const auto& [q, p, f] : std::span(rows).first(3)) {
            std::cout << " (" << q << ", " << p << ", " << f << ")";
        }
        std::cout << "\nПервые элементы трёх массивов SoA\n";
        const auto value = [](std::int64_t n) { return n; };
        preview("  q", soa.quantities, value);
        preview("  p", soa.unit_prices_minor, value);
        preview("  f", soa.fixed_fees_minor, value);
        compare("Массив структур (AoS)", "Структура массивов (SoA)", sums, sums,
            [&](bool columns, std::size_t passes, Charges& out) {
                if (columns) return timed(passes, [&] { calc::calculate_soa_fields(soa, out); });
                return timed(passes, [&] { calc::calculate_aos_fields(rows, out); });
            },
            "Здесь нужны все три поля. При чтении только части полей соотношение может измениться.");
    } else if (topic == Topic::locality) {
        std::cout << "\nЧитаем один массив по индексам. Результат всегда записываем подряд.\n";
        const auto ordered = calc::make_index_order(count, false, seed);
        const auto mixed = calc::make_index_order(count, true, seed);
        const auto index = [](std::uint32_t i) { return i; };
        preview("Порядок чтения до перемешивания", ordered, index);
        preview("Порядок чтения после перемешивания", mixed, index);
        compare("Индексы по порядку", "Перемешанные индексы", sums, reference(rows, mixed),
            [&](bool shuffled, std::size_t passes, Charges& out) {
                const auto& order = shuffled ? mixed : ordered;
                return timed(passes, [&] { calc::calculate_aos_indexed(rows, order, out); });
            },
            "При чтении подряд соседние данные могут уже находиться в кэше.\n"
            "Сравните малый и большой массивы. По времени нельзя определить число промахов кэша.");
    } else if (topic == Topic::simd) {
        std::cout << "\nСравним обработку по одной записи и парами. Все пары подходят для SSE2.\n";
        std::cout << "Первая пара начислений, коп.\n";
        for (std::size_t i = 0; i < 2; ++i) {
            const auto& [q, p, f] = rows[i];
            std::cout << "  " << q << " × " << p << " + " << f << " = " << sums[i] << '\n';
        }
        compare("Скалярный расчёт", "Векторный расчёт SSE2", sums, sums,
            [&](bool pairs, std::size_t passes, Charges& out) {
                if (pairs) return timed(passes, [&] { calc::calculate_aos_simd(rows, out); });
                return timed(passes, [&] { calc::calculate_aos_scalar_opt(rows, out); });
            },
            "Одна векторная команда работает сразу с двумя значениями.\n"
            "Время включает также подготовку пар и проверки. Ускорение вдвое не гарантировано.");
    }
}

}  // namespace demo
