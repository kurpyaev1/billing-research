"""Exercise the actual console application. No speed or machine model is assumed."""
import os
import re
import subprocess
import sys
import unittest


PROGRAM, SCENARIO = sys.argv[1:]


class Demo(unittest.TestCase):
    def session(self, commands):
        result = subprocess.run([PROGRAM], input=commands, capture_output=True,
                                encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return result.stdout

    def test_menu(self):
        text = self.session("abc\n3x\n9\n1\n4\n0\n8\n0\n0\n")
        self.assertEqual(text.count("Выберите целое число"), 3)
        self.assertIn("Кэш хранит", text)
        self.assertNotIn("Прогрев", text)
        self.assertNotIn("Итог", text)
        for partial in ("", "2\n", "4\n", "8\n1\n"):
            self.assertIn("Учебное меню", self.session(partial))

    def test_formula(self):
        text = self.session("2\n\n2\n0 15000 1500\n2\n1 9223372036854775807 0\n0\n")
        self.assertIn("37500 + 500 = 38000 коп.", text)
        self.assertIn("0 + 1500 = 1500 коп.", text)
        self.assertIn("= 9223372036854775807 коп.", text)

    def test_invalid(self):
        text = self.session("2\n3 5\n3+4+5\n1 2 3 x\n9223372036854775808 1 1\n0 -1 2\n"
                            "9223372036854775807 2 0\n1 9223372036854775807 1\n1 2 3\n0\n")
        self.assertEqual(text.count("Нужны три"), 4)
        self.assertIn("Отрицательные", text)
        self.assertEqual(text.count("Переполнение."), 2)
        self.assertIn("2 + 3 = 5 коп.", text)

    def check_pair(self, topic, labels):
        text = self.session(f"{topic}\n4\n1\n0\n")
        self.assertIn("Записей в массиве — 4096", text)
        self.assertIn("Поэлементная сверка с эталоном пройдена", text)
        self.assertEqual(text.count("Учебное меню"), 2)
        for name in labels:
            self.assertIn(name, text)
        times = re.findall(r"— ([0-9.]+) \[([0-9.]+), ([0-9.]+)\]", text)
        self.assertEqual(len(times), 2)
        for sample in times:
            median, low, high = map(float, sample)
            self.assertGreater(low, 0)
            self.assertLessEqual(low, median)
            self.assertLessEqual(median, high)
        self.assertIn("Отношение времени", text)

    def test_layout(self):
        self.check_pair(3, ("Массив структур (AoS)", "Структура массивов (SoA)"))

    def test_locality(self):
        self.check_pair(4, ("Индексы по порядку", "Перемешанные индексы"))

    def test_branch(self):
        self.check_pair(5, ("Чередование 0 и 7", "Перемешанные значения"))

    def test_simd(self):
        self.check_pair(6, ("Скалярный расчёт", "Векторный расчёт SSE2"))

    def test_threads(self):
        if len(os.sched_getaffinity(0)) >= 2:
            self.check_pair(7, ("Один поток —", "Два потока —"))
        else:
            self.test_single_cpu()

    def test_single_cpu(self):
        # Restrict only this test process and the child it launches.
        cpus = os.sched_getaffinity(0)
        try:
            os.sched_setaffinity(0, {min(cpus)})
            text = self.session("7\n1\n0\n")
        finally:
            os.sched_setaffinity(0, cpus)
        self.assertIn("нужны два доступных логических процессора", text)
        self.assertNotIn("Отношение времени", text)
        self.assertEqual(text.count("Учебное меню"), 2)

    def test_quiz(self):
        answers = "2\n1\n3\n1\n2\n3\n1\n2\n3\n2\n"
        text = self.session("8\n9\n" + answers + "8\n1\n" + answers[2:] + "0\n")
        self.assertEqual(text.count("Вопрос "), 20)
        self.assertIn("Итог — 10 из 10.", text)
        self.assertIn("Правильный ответ — 2.", text)
        self.assertIn("Итог — 9 из 10.", text)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "Demo.test_" + SCENARIO])
