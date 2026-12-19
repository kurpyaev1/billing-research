#include "demo.hpp"
#include "hardware.hpp"

#ifdef _WIN64
#include <windows.h>
#endif

#include "cpu_research/tariff.hpp"

#include <array>
#include <cctype>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace demo {
namespace {

std::string read_line(std::string_view prompt) {
    std::cout << prompt << std::flush;
    std::string line;
    if (!std::getline(std::cin, line)) throw EndOfInput{};
    return line;
}

void theory() {
    std::cout << R"(
Как устроен опыт

Тарификация. Для каждой операции умножаем количество услуг q на цену p
и прибавляем фиксированную плату f. Денежные суммы выражены в копейках.

Память. Кэш хранит копии участков памяти. При чтении соседних записей
процессор может использовать данные из уже загруженной строки кэша.
В массиве структур (AoS) рядом лежат q, p, f одной операции.
В структуре массивов (SoA) каждое поле хранится в отдельном массиве.

Условный переход. При q = 0 базовый алгоритм пропускает деление.
Процессор прогнозирует путь выполнения. При ошибке прогноза приходится
отбрасывать работу, выполненную по неверному пути.

Векторные команды (SIMD) обрабатывают несколько значений за один шаг.
Здесь команды SSE2 позволяют рассчитать две подходящие записи за шаг.

Поток выполняет свою часть программы. Два логических процессора могут
делить ресурсы одного физического ядра. Ускорение зависит от размещения
потоков, затрат на синхронизацию и доступа к памяти.

Как читать результаты. Наносекунда (нс) — миллиардная доля секунды.
Меньшее время на начисление означает более быстрый расчёт. Медиана —
среднее по положению значение после сортировки результатов.
Повторите опыт с другим объёмом данных и сравните выводы.
)";
}

void formula() {
    std::cout << "\nA = q × p + f. Введите три целых неотрицательных числа через пробел.\n"
                 "q — количество услуг, p — цена в копейках, f — плата в копейках.\n";
    for (;;) {
        const auto line = read_line("Enter — пример 3 12500 500, 0 — назад. Ваш ввод > ");
        if (line == "0") return;
        cpu_research::TariffInput row{3, 12500, 500};
        auto& [q, p, f] = row;
        if (!line.empty()) {
            std::istringstream input(line);
            std::string extra;
            if (!(input >> q) || !std::isspace(input.peek()) ||
                !(input >> p) || !std::isspace(input.peek()) ||
                !(input >> f) || input >> extra) {
                std::cout << "Нужны три целых числа в диапазоне int64.\n";
                continue;
            }
        }
        try {
            // Derive intermediate values only after the reference has validated the result.
            const auto total = cpu_research::calculate_charge(row);
            const auto variable = total - f;
            std::cout << "\n1. Аргументы допустимы.\n"
                      << "2. Стоимость услуг  " << q << " × " << p << " = " << variable << " коп.\n"
                      << "3. Начисление  " << variable << " + " << f << " = " << total << " коп.\n";
            if (q == 0) std::cout << "При нулевом количестве сохраняется фиксированная плата.\n";
            return;
        } catch (const std::invalid_argument&) {
            std::cout << "Отрицательные значения недопустимы.\n";
        } catch (const std::overflow_error&) {
            std::cout << "Переполнение. Произведение или сумма выходит за пределы int64.\n";
        }
    }
}

}  // namespace

int choice(std::string_view prompt, int maximum) {
    for (;;) {
        std::istringstream input(read_line(prompt));
        int value{};
        std::string extra;
        if ((input >> value) && !(input >> extra) && value >= 0 && value <= maximum) {
            return value;
        }
        std::cout << "Выберите целое число от 0 до " << maximum << ".\n";
    }
}

void run() {
    std::cout << "Тарификационные вычисления на многоядерных процессорах\n"
                 "с учётом иерархии памяти\n";
    show_hardware();
    constexpr std::array<std::size_t, 3> sizes{4096, 100000, 1000000};
    for (;;) {
        std::cout << R"(
Учебное меню
  1. Теоретические сведения
  2. Расчёт одного начисления
  3. Размещение данных в памяти (AoS и SoA)
  4. Локальность обращений к памяти
  5. Предсказание условных переходов
  6. Векторные вычисления (SSE2)
  7. Многопоточная обработка
  8. Проверка знаний
  0. Выход
)";
        const int item = choice("Выберите пункт > ", 8);
        switch (item) {
        case 0: return;
        case 1: theory(); break;
        case 2: formula(); break;
        case 8: quiz(); break;
        default:
            std::cout << "\nКоличество записей\n"
                         "  1. 4 096\n  2. 100 000\n  3. 1 000 000\n  0. Назад\n";
            const int size = choice("Выберите объём > ", 3);
            if (size) experiment(static_cast<Topic>(item), sizes[size - 1]);
        }
    }
}

}  // namespace demo

int main() {
#ifdef _WIN64
    // Keep an existing terminal's settings intact after the demo closes.
    struct ConsoleEncoding {
        const UINT previous = GetConsoleOutputCP();
        ConsoleEncoding() { if (previous) SetConsoleOutputCP(CP_UTF8); }
        ~ConsoleEncoding() { if (previous) SetConsoleOutputCP(previous); }
    } console_encoding;
#endif
    try {
        demo::run();
    } catch (const demo::EndOfInput&) {
        std::cout << '\n';
    } catch (const std::exception& e) {
        std::cerr << "\nОшибка демонстрации. " << e.what() << '\n';
        return 1;
    }
}
