# Сборка из исходного кода

Чтобы просто запустить программу, [скачайте готовую версию](../README.md). Для сборки из исходников нужны Git, CMake 3.20 или новее и компилятор с поддержкой C++20.

```bash
git clone https://github.com/kurpyaev1/billing-research.git
cd billing-research
```

Полный набор исследовательских программ рассчитан на Linux x86-64. В Windows собираются учебное приложение и его тесты. Обе версии используют одни и те же функции расчёта. По умолчанию библиотеки времени выполнения компилятора подключаются статически. Для локальной отладки можно указать `-DBILLING_DEMO_STATIC=OFF`.

## Windows x64

Используйте Ninja и MinGW-w64 GCC с поддержкой потоков из среды MSYS2 UCRT64. Для тестов нужен Python 3. Запустите в PowerShell из корня проекта с UCRT64 в начале PATH.

```powershell
cmake -S . -B build/Release -G Ninja -DCMAKE_CXX_COMPILER=g++ -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
cmake --build build/Release --parallel 2
ctest --test-dir build/Release --output-on-failure
.\build\Release\billing_demo.exe
```

## Linux x86-64

Установка зависимостей в Debian 13 или Ubuntu 24.04 с настроенными репозиториями пакетов

```bash
sudo apt install build-essential cmake ninja-build python3 libgtest-dev binutils
```

Из корня проекта выполните

```bash
cmake -S . -B build/Release -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
cmake --build build/Release --parallel 2
ctest --test-dir build/Release --output-on-failure
```

## Что проверяет сборка

В Linux выполняются 137 проверок, включая 13 сценариев учебного режима. В Windows выполняются эти же 13 сценариев. [Описание проверок](TESTING.md) и [журналы GitHub Actions](https://github.com/kurpyaev1/billing-research/actions/workflows/ci.yml) позволяют проверить результат для нужного коммита.

Если нужна только учебная программа, замените `-DBUILD_TESTING=ON` на `-DBUILD_TESTING=OFF` при конфигурации и соберите цель `billing_demo`. В этом случае CTest запускать не нужно.

```bash
cmake --build build/Release --target billing_demo --parallel 2
```

[GitHub Actions](../.github/workflows/ci.yml) проверяет зависимости файлов и сохраняет архивы успешных сборок. Архивы отдельных запусков CI имеют ограниченный срок хранения. Для распространения используйте [готовые выпуски](https://github.com/kurpyaev1/billing-research/releases).

## Контрольный запуск измерительной программы в Linux

Из корня проекта после полной сборки запустите сравнение трёх вариантов расчёта

```bash
./build/Release/layout_simd_benchmark \
  --layout aos --events 1000000 --passes 5 --trials 7 --rotation 0
```

Программа создаёт миллион записей, вычисляет эталонные суммы и прогревает три варианта расчёта. Одно измерение включает пять проходов. В каждом из семи повторов порядок вариантов меняется циклически.

| Значение `mode` | Что выполняет программа |
| --- | --- |
| `baseline_fields` | Передаёт три поля по значению и проверяет допустимость умножения через деление |
| `scalar_opt` | Выполняет скалярный расчёт со встроенными проверками переполнения |
| `simd` | Обрабатывает подходящие пары записей командами SSE2 |

При успехе программа возвращает код 0 и выводит заголовок CSV и **21 строку данных**. Время на одно начисление указано в `ns_per_charge`. Для этого набора во всех строках ожидается `fingerprint` = `10220362912272366714`. После каждого измерения программа также сравнивает каждую сумму с эталоном. Время зависит от компьютера и текущей нагрузки.

Для раздельных массивов замените `--layout aos` на `--layout soa`. Автономная проверка `./build/Release/layout_parallel_smoke` сама выбирает доступный логический процессор для теста привязки.

Цели `run_layout_parallel_matrix` и `run_layout_final_validation` проверяют модель процессора и топологию исходного стенда. Для итоговой проверки также нужны архивы измерений автора. Обе цели запускаются отдельно от сборки и CTest.
