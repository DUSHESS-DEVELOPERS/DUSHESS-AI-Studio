"""Контракт учителя при дистилляции."""

import unittest

from backend.training.teacher import InvalidSample, decode


class TeacherFormat(unittest.TestCase):
    def test_local_quotes(self):
        pair = decode(
            'QUESTION: Назови букву "Я".\nANSWER: «Я»', local=True, review=False
        )
        self.assertEqual(pair["answer"], "«Я»")
        result = decode(
            'SCORE: 0/100\nANSWER: "Я"\nCRITIQUE: Пропущена буква "Я".',
            local=True,
            review=True,
        )
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["answer"], '"Я"')

    def test_json(self):
        fence = chr(96) * 3
        data = decode(
            fence + 'json\n{"score":100,"critique":"Верно","answer":"4"}\n' + fence,
            review=True,
            local=False,
        )
        self.assertEqual(data["score"], 100)

    def test_invalid(self):
        for text in [
            '{"answer":"Неверно","critique":"Предложение "1 + 9 = 10"."}',
            '{"score":false,"critique":"OK","answer":"4"}',
            '{"score":"NaN","critique":"OK","answer":"4"}',
            '{"score":101,"critique":"OK","answer":"4"}',
            '{"score":50,"critique":"","answer":"4"}',
            '{"score":20,"critique":"Неверно","answer":42}',
            'SCORE: 10\nCRITIQUE: "Сложно ответить".',
            "SCORE: 10\nANSWER: 4\nANSWER: 5\nCRITIQUE: Ошибка.",
            "[]",
        ]:
            with self.subTest(text=text), self.assertRaises(InvalidSample):
                decode(text, review=True, local=True)
