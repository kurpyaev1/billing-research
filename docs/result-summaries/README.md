# Сводки экспериментальных серий

[Проверка результатов и примеры расчётов](../RESULTS.md) · [Запуск экспериментов](../REPRODUCIBILITY.md)

Для каждого CSV указан путь относительно каталога `results/` в архиве автора. Имена серий соответствуют приложению А. В таблице приведены и две дополнительные серии сравнения способов вызова из таблицы 2.3. Содержимое CSV сохранено без изменения чисел. При публикации окончания строк приведены к LF.

| CSV в репозитории | Файл исходной серии | Строк данных |
| --- | --- | ---: |
| [stage07-original-perf.csv](stage07-original-perf.csv) | `perf-20261122-120555/summary.csv` | 6 |
| [stage08-call-layout.csv](stage08-call-layout.csv) | `layout-calls-20261206-114834/summary.csv` | 2 |
| [stage08-call-layout-121644.csv](stage08-call-layout-121644.csv) | `layout-calls-20261206-121644/summary.csv` | 2 |
| [stage08-call-layout-122001.csv](stage08-call-layout-122001.csv) | `layout-calls-20261206-122001/summary.csv` | 2 |
| [stage09-value-perf.csv](stage09-value-perf.csv) | `layout-call-perf-20261206-122017/summary.csv` | 10 |
| [stage10-cache-medians.csv](stage10-cache-medians.csv) | `cache-sweep-20261206-125114/medians.csv` | 24 |
| [stage10-cache-sweep.csv](stage10-cache-sweep.csv) | `cache-sweep-20261206-125114/comparison.csv` | 12 |
| [stage11-access-branch.csv](stage11-access-branch.csv) | `access-branch-20261206-135018/comparison.csv` | 10 |
| [stage11-access-medians.csv](stage11-access-medians.csv) | `access-branch-20261206-135018/medians.csv` | 24 |
| [stage12-batching.csv](stage12-batching.csv) | `batch-20261206-151722/summary.csv` | 32 |
| [stage12-run-medians.csv](stage12-run-medians.csv) | `batch-20261206-151722/run_medians.csv` | 160 |
| [stage13-1-simd.csv](stage13-1-simd.csv) | `simd-experiment-20261206-171555/summary.csv` | 12 |
| [stage13-vectorization.csv](stage13-vectorization.csv) | `simd-20261206-153407/vectorization-overview.csv` | 11 |
| [stage14-parallel.csv](stage14-parallel.csv) | `parallel-20261206-174253/medians.csv` | 32 |
| [stage15-replay-medians.csv](stage15-replay-medians.csv) | `final-validation-20261206-180539/replay-medians.csv` | 32 |
| [stage15-replay.csv](stage15-replay.csv) | `final-validation-20261206-180539/replay-comparisons.csv` | 8 |

## Как читать сводки

- `events` — количество записей за проход, `passes` — число проходов. Поля с суффиксом `_ns` содержат наносекунды, `_ms` — миллисекунды, `_pct` — проценты.
- `NA` означает отсутствие измерения. При сравнении счётчиков выбирайте одинаковый профиль и размер данных. Показатели времени и счётчиков разных профилей могут относиться к разным запускам.
- В файлах этапа 08 столбцы `soa_ref_vs_aos_ref` и `soa_values_vs_aos_values` содержат отношение времени AoS к времени SoA. Для процентов из таблицы 2.3 берите исходные медианы времени по формуле из [разбора](../RESULTS.md).
- Сводки этапов 07 и 09 содержат строки отдельных запусков. В файле `stage12-run-medians.csv` одна строка соответствует медиане одного режима в одном запуске. Для этапа 15 сохранены и медианы режимов, и сравнения.
- Исходные журналы perf, полные листинги, двоичные файлы и системные отчёты хранятся отдельно. Эти CSV позволяют проверить опубликованные сравнения. Полный аудит исходных запусков требует архивов автора.
