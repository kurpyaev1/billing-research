# КП-1 — переход на GoogleTest

## Решение

В первой курсовой использовать GoogleTest для unit-тестов и CTest для их запуска.
Данный шаг заменяет только тестовую программу и способ её регистрации.
`cpu/include/cpu_research/tariff.hpp` и `cpu/src/tariff.cpp` не изменены.
Финансовые правила диагностической нагрузки не меняются.

## Установка зависимости

В Debian 13 (WSL2 и позднее Mac mini):

```bash
sudo apt update
sudo apt install libgtest-dev
```

Пакет Debian 13 `libgtest-dev`: GoogleTest 1.16.0-1. Точную установленную
версию записать в журнал окружения: `dpkg-query -W libgtest-dev`.
Отклонения версий на разных стендах фиксировать, а не скрывать.

CMake ищет установленный пакет через `find_package(GTest CONFIG REQUIRED)`.
Интернет при каждом `cmake` не требуется. Вместо собственного `main()`
тесты связываются с `GTest::gtest_main`.

`gtest_discover_tests(tariff_tests)` регистрирует каждый `TEST(...)`
как отдельный тест CTest. Поэтому ожидается 20 тестов CTest вместо
одной программы с 20 внутренними проверками.

## Перенос в существующий каталог

1. Сохранить резервные копии двух файлов:

   ```bash
   cd ~/projects/billing-research
   cp CMakeLists.txt CMakeLists.txt.before-gtest
   cp cpu/tests/tariff_tests.cpp cpu/tests/tariff_tests.cpp.before-gtest
   ```

2. Заменить **только** `CMakeLists.txt` и `cpu/tests/tariff_tests.cpp`
   файлами из пакета миграции. Добавить этот документ в `docs/`.
3. Не удалять `cpu/src/tariff.cpp`, `cpu/include/` и `src/main.cpp`.

## Проверка Debug

```bash
cmake -S . -B build-debug -G Ninja \
  -DCMAKE_BUILD_TYPE=Debug -DCMAKE_CXX_COMPILER=g++ -DBUILD_TESTING=ON
cmake --build build-debug
ctest --test-dir build-debug --show-only
ctest --test-dir build-debug --output-on-failure
./build-debug/tariff_tests --gtest_list_tests
```

Ожидается 20 именованных сценариев и итог CTest `20/20`.
Это ожидаемый результат, а не заявленная проверка на машине пользователя.

## Проверка Release

```bash
cmake -S . -B build-release -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ -DBUILD_TESTING=ON
cmake --build build-release
ctest --test-dir build-release --output-on-failure
```

## Что проверяют тесты

- 11 сценариев точного результата, включая границы `int64_t`;
- 5 сценариев исключения `std::invalid_argument`;
- 4 сценария исключения `std::overflow_error`.

Все 20 входных наборов и ожиданий скопированы из исходного `tariff_tests.cpp`.
При проверке исключения результат функции игнорируется намеренно через
`static_cast<void>(...)`: функция объявлена `[[nodiscard]]`.

## Ограничения

Unit-тесты не измеряют производительность. Для AoS, SoA, SIMD и потоков
позднее потребуются отдельные тесты эквивалентности и бенчмарки.

При отсутствии `libgtest-dev` конфигурирование с `BUILD_TESTING=ON`
должно завершаться сообщением о ненайденном GTest, а не скачивать
произвольный пакет из интернета. При `BUILD_TESTING=OFF` основные цели
должны конфигурироваться без GoogleTest.

Проверка GoogleTest в среде помощника может быть недоступна, если пакет
не установлен; результаты работы на чужой системе не подменяют проверку
на Debian WSL2 пользователя.
