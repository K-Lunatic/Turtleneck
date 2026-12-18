import unittest
from unittest.mock import Mock

from providers.moodle_provider import MoodleTLSProvider


class TermTests(unittest.TestCase):
    def check(self, semester, expected=None, empty=True):
        session = Mock(base_url="https://tls.kku.ac.kr")
        path = "/local/ubion/user/"
        course = '<a href="/course/view.php?id=23">Course</a>'
        page = ('<select name="year"><option selected value="2026"></option></select>'
                f'<select name="semester"><option value="{semester}" selected="selected"></option></select>'
                + ("참여중인 강좌가 없습니다." if empty else course))
        session.get.side_effect = lambda url: page if url == path else course
        data = MoodleTLSProvider(session).get_courses("student")
        self.assertEqual(data[0]["id"], "tls-course-23")
        if expected:
            self.assertEqual(session.get.call_args.args[0], path + "?year=2026&semester=" + expected)
        else:
            self.assertFalse(any("semester=" in call.args[0] for call in session.get.call_args_list))

    def test_empty_break(self):
        self.check("21", "20")
        self.check("11", "10")

    def test_regular_or_enrolled(self):
        self.check("20")
        self.check("21", empty=False)

    def test_history(self):
        session = Mock(base_url="https://tls.kku.ac.kr")
        provider = MoodleTLSProvider(session)
        provider._courses = [{"id": "current"}]
        controls = ('<select name="year"><option value="2023" selected></option></select>'
                    '<select name="semester"><option value="20" selected></option></select>')
        session.get.return_value = controls + '<a href="/course/view.php?id=23">Course</a>' * 2
        self.assertEqual([r["id"] for r in provider.get_term_courses("2023", "20")], ["tls-course-23"])
        self.assertEqual(provider.get_courses("student"), [{"id": "current"}])
        with self.assertRaises(ValueError):
            provider.get_term_courses("2022", "20")
        session.get.return_value = controls + "참여중인 강좌가 없습니다."
        self.assertEqual(provider.get_term_courses("2023", "20"), [])
        session.get.return_value = controls
        with self.assertRaises(ValueError):
            provider.get_term_courses("2023", "20")
