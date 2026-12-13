"""Backward-compatible facade combining modular evolution test mixins."""
import unittest

from tests.evolution.base import BaseEvolutionTestCase, _FakeBot, _FakeSentMsg  # noqa: F401
from tests.evolution.part1_core import Part1CoreMixin
from tests.evolution.part2_web_and_student import Part2WebAndStudentMixin
from tests.evolution.part3_phone_and_vision import Part3PhoneAndVisionMixin
from tests.evolution.part4_skills_and_reminders import Part4SkillsAndRemindersMixin


class TestA3melyEvolution(
    Part1CoreMixin,
    Part2WebAndStudentMixin,
    Part3PhoneAndVisionMixin,
    Part4SkillsAndRemindersMixin,
    BaseEvolutionTestCase,
):
    pass


if __name__ == "__main__":
    unittest.main()
