# Проверка корректности

[Сборка и запуск CTest](../README.md) требуют установленного GoogleTest. CMake ищет пакет в системе. При `BUILD_TESTING=OFF` полная проверка через CTest и цель `run_layout_final_validation` недоступны.

## Состав проверок

В состав CTest входят модульные тесты GoogleTest, автономные проверки и короткие запуски измерительных программ. Числа соответствуют [группам проверок проекта](../tools/run-stage15-validation.py).

| Группа | Проверок | Что проверяется |
| --- | ---: | --- |
| [Эталон](../cpu/tests/tariff_tests.cpp) | 20 | Точные суммы, нулевые значения, отрицательные аргументы и два вида переполнения |
| [AoS и SoA](../cpu/tests/layout_tests.cpp) | 15 | Преобразование данных, длины массивов, результат и ошибки |
| [Передача полей](../cpu/tests/layout_call_experiment_tests.cpp) | 12 | Совпадение с эталоном и типы исключений |
| [Профилирование вызова](../cmake/layout-call-perf.cmake) | 2 | Запуск для двух представлений |
| [Рабочий набор](../cmake/layout-cache-sweep.cmake) | 2 | Проход по AoS и SoA |
| [Доступ и ветвления](../cpu/tests/layout_access_branch_tests.cpp) | 19 | Порядок индексов, состав записей, расчёт по индексам |
| [Пакеты](../cpu/tests/layout_batch_tests.cpp) | 18 | Размер пакета, неполный пакет, эквивалентность |
| [Контрольный пример векторизации](../cpu/experiments/simd_probe_check.cpp) | 1 | Результат диагностических вычислений |
| [Скалярный и векторный расчёт](../cpu/tests/layout_simd_experiment_tests.cpp) | 21 | Нечётная длина, переход к скалярной обработке, ошибки в паре |
| [Потоки](../cpu/tests/layout_parallel_tests.cpp) | 14 | Разбиение диапазонов, эквивалентность, приоритет ошибки, привязка |
| **Всего** | **124** | **Критерий приёмки — все проверки пройдены, без пропусков** |

Для вывода списка и повторного запуска отдельных групп из корня проекта выполните

```bash
ctest --test-dir build/Release -N
ctest --test-dir build/Release -R '^Tariff' --output-on-failure
ctest --test-dir build/Release -R '^(LayoutSimdExperiment|LayoutParallel)\.' --output-on-failure
```

[Автономная проверка потоков](../cpu/tests/layout_parallel_smoke.cpp) выбирает разрешённый логический процессор и проверяет закрепление потока. При отказе проверьте ограничения среды на управление привязкой.

## Подтверждённая проверка

6 декабря 2026 года [GitHub Actions](https://github.com/kurpyaev1/billing-research/actions/runs/47686465930) собрал [коммит dccfa8f](https://github.com/kurpyaev1/billing-research/commit/dccfa8fc0e2225cfde385f03877dcaa75239ff83) на Ubuntu 24.04 с GCC 13.3.0 в конфигурации Release. CTest подтвердил прохождение всех 124 проверок. Этот запуск соответствует источнику [13] пояснительной записки.

Для другой версии выберите её коммит в [списке запусков](https://github.com/kurpyaev1/billing-research/actions/workflows/ci.yml) и откройте шаг CTest. Сборка и тесты проверяют работоспособность. Данные о производительности получены на [физическом стенде](REPRODUCIBILITY.md).

Перед отправкой изменений в GitHub выполните `git diff --cached --check` и `python3 tools/preflight_publication.py` из рабочего каталога Git. Скрипт проверяет файлы в индексе, включая наличие подключённых заголовков. Перед публикацией также просмотрите содержимое изменений.
