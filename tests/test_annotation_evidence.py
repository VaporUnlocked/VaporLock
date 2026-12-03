"""Regression cases for conservative local multi-view annotation."""

from dataclasses import dataclass, field
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from annotation_evidence import merge_views


@dataclass
class Observation:
    class_id: int = 0
    score: float = .9
    box: tuple = (10., 10., 50., 50.)
    mask_coefficients: object = None
    polygon: list = field(default_factory=list)


def retained(views):
    return merge_views(views, .85, source_size=(100, 100))


class AnnotationEvidenceTests(unittest.TestCase):
    def test_later_detection_is_retained_for_review(self):
        labels, evidence = retained([[], [Observation()], [Observation()]])
        self.assertEqual(len(labels), 1)
        self.assertEqual(evidence['support'], [2])
        self.assertEqual(evidence['signals'], ['disagreement', 'uncertain'])

    def test_association_and_strict_agreement_are_independent(self):
        labels, evidence = retained([[Observation()], [Observation(box=(14., 10., 54., 50.))]])
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].box, (12., 10., 52., 50.))
        self.assertEqual(evidence['support'], [2])
        self.assertIn('uncertain', evidence['signals'])

    def test_consistent_positive_is_stable(self):
        labels, evidence = retained([[Observation()], [Observation()]])
        self.assertEqual(len(labels), 1)
        self.assertEqual(evidence, {'signals': [], 'views': 2, 'support': [2]})

    def test_one_view_and_no_detections_remain_unconfirmed(self):
        for views in ([[Observation()]], [[], []]):
            with self.subTest(views=views):
                self.assertIn('uncertain', retained(views)[1]['signals'])

    def test_classes_remain_distinct(self):
        labels, evidence = retained([[Observation()], [Observation(class_id=1)]])
        self.assertEqual([item.class_id for item in labels], [0, 1])
        self.assertIn('disagreement', evidence['signals'])

    def test_a_view_cannot_count_two_detections_toward_one_candidate(self):
        labels, evidence = retained([[Observation()], [Observation(), Observation()]])
        self.assertEqual(len(labels), 2)
        self.assertEqual(evidence['support'], [2, 1])
        self.assertIn('disagreement', evidence['signals'])

    def test_a_failed_mask_never_creates_a_box(self):
        for polygon in ([], [(1., 1.), (2., 2.), (3., 3.)], [(1., 1.), (1., 2.), (float('nan'), 3.)]):
            with self.subTest(polygon=polygon):
                labels, evidence = retained([[Observation(mask_coefficients=object(), polygon=polygon)]])
                self.assertEqual(labels, [])
                self.assertIn('uncertain', evidence['signals'])

    def test_a_real_polygon_is_preserved_but_needs_review(self):
        polygon = [(10., 10.), (20., 10.), (20., 20.)]
        labels, evidence = retained([
            [Observation(mask_coefficients=object(), score=.99)],
            [Observation(mask_coefficients=object(), polygon=polygon, score=.85)],
        ])
        self.assertEqual([item.polygon for item in labels], [polygon])
        self.assertIn('uncertain', evidence['signals'])


if __name__ == '__main__':
    unittest.main()
