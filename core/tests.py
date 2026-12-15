from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from .academic_services import (
    DEFAULT_INSIGHT_VERDICTS,
    build_result_insight,
    grade_from_percentage,
)


class GradeFromPercentageTests(SimpleTestCase):
    def test_grade_boundaries(self):
        cases = [
            ("100", "A1", "5.00"),
            ("75", "A1", "5.00"),
            ("74.99", "B2", "4.50"),
            ("70", "B2", "4.50"),
            ("69.99", "B3", "4.00"),
            ("65", "B3", "4.00"),
            ("64.99", "C4", "3.50"),
            ("60", "C4", "3.50"),
            ("59.99", "C5", "3.00"),
            ("55", "C5", "3.00"),
            ("54.99", "C6", "2.50"),
            ("50", "C6", "2.50"),
            ("49.99", "D7", "2.00"),
            ("45", "D7", "2.00"),
            ("44.99", "E8", "1.00"),
            ("40", "E8", "1.00"),
            ("39.99", "F9", "0.00"),
            ("0", "F9", "0.00"),
        ]
        for percentage, expected_grade, expected_points in cases:
            with self.subTest(percentage=percentage):
                grade, points, _remark = grade_from_percentage(Decimal(percentage))
                self.assertEqual(grade, expected_grade)
                self.assertEqual(points, Decimal(expected_points))


class ResultInsightTests(SimpleTestCase):
    def test_default_masked_weakness_label_is_complete(self):
        self.assertEqual(DEFAULT_INSIGHT_VERDICTS["masked_weakness"], "Masked Weakness")

    def test_masked_weakness_uses_matching_default_label(self):
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("89.00")},
                {"grade": "F9", "percentage": Decimal("35.00")},
            ],
        )
        self.assertEqual(result["verdict"], "Masked Weakness")

    def test_masked_weakness_message_does_not_assume_f9_grades(self):
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("100.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
            ],
        )
        self.assertEqual(result["verdict"], "Masked Weakness")
        self.assertNotIn("F9", result["message"])

    def test_school_can_override_masked_weakness_label(self):
        school = SimpleNamespace(
            custom_insight_verdicts={"masked_weakness": "Uneven Performance"}
        )
        result = build_result_insight(
            Decimal("62.00"),
            Decimal("2.30"),
            [
                {"grade": "A1", "percentage": Decimal("79.00")},
                {"grade": "D7", "percentage": Decimal("45.00")},
            ],
            school=school,
        )
        self.assertEqual(result["verdict"], "Uneven Performance")

    def test_empty_score_rows_return_no_insight(self):
        result = build_result_insight(Decimal("0"), Decimal("0"), [])
        self.assertEqual(result, {"verdict": "", "tone": "secondary", "message": ""})
