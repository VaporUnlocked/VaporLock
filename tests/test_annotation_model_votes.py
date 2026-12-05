"""Model voting in source coordinates and the provisional YOLO export gate."""
from dataclasses import dataclass, field, replace
from itertools import permutations
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from annotation_evidence import merge_model_views
from annotation_review import content_approval, effective_runs_per_model, required_run_votes, stable_positive


@dataclass
class Box:
    class_id: int = 0
    score: float = .9
    box: tuple = (10., 10., 50., 50.)
    polygon: list = field(default_factory=list)
    mask_coefficients: object = None


def vote(*models, iou=.8):
    return merge_model_views(models, iou, source_size=(200, 200))


class AnnotationModelVotes(unittest.TestCase):
    def test_quorum_rounds_up_and_minimum_applies(self):
        self.assertEqual([effective_runs_per_model(n, 1) for n in range(1, 6)], [1, 2, 3, 4, 5])
        self.assertEqual([required_run_votes(n, 1) for n in range(1, 6)], [1, 2, 6, 10, 15])
        self.assertEqual(required_run_votes(3, 4), 8)
        self.assertEqual(required_run_votes(2, 7), 7)
        self.assertEqual(effective_runs_per_model(3, 11), 11)

    def test_five_of_nine_fails_and_six_of_nine_passes(self):
        def run_counts(counts):
            return vote(*([[Box()]] * count + [[]] * (3 - count) for count in counts))
        labels, info = run_counts((3, 1, 1))
        self.assertEqual(labels, [])
        self.assertEqual(info['rejected'], [{'class_id': 0, 'box': [10., 10., 50., 50.], 'votes': 5}])
        self.assertIn('disagreement', info['signals'])
        for counts in ((3, 2, 1), (2, 2, 2), (3, 3, 0)):
            with self.subTest(counts=counts):
                labels, info = run_counts(counts)
                self.assertEqual(len(labels), 1)
                self.assertEqual((info['mode'], info['models'], info['runs'], info['required']),
                                 ('pass-vote', 3, 3, 6))
                self.assertEqual((info['support'], info['signals']), ([6], []))

    def test_two_models_can_qualify_from_one_models_runs(self):
        first, second = Box(), Box(box=(100., 100., 150., 150.))
        labels, info = vote([[first], [first]], [[second], [second]])
        self.assertCountEqual([item.box for item in labels], [first.box, second.box])
        self.assertEqual((info['support'], info['required'], info['signals']), ([2, 2], 2, []))

    def test_later_runs_and_each_object_have_independent_support(self):
        left, right = Box(), Box(box=(110., 10., 150., 50.))
        labels, evidence = vote([[left], [left, right], [left, right]],
                                [[], [right], [right]], [[], [right], [right]])
        self.assertEqual([item.box for item in labels], [right.box])
        self.assertEqual((evidence['support'], evidence['rejected'][0]['votes']), ([6], 3))

    def test_object_position_and_confidence_weight_every_voting_run_equally(self):
        left = Box(score=.8)
        shifted = replace(left, box=(12., 10., 52., 50.), score=.95)
        labels, info = vote([[left]] * 3, [[left]] + [[shifted]] * 2, [[]] * 3)
        self.assertEqual(labels[0].box, left.box)
        self.assertAlmostEqual(labels[0].score, (.8 * 4 + .95 * 2) / 6)
        self.assertEqual(info['support'], [6])

    def test_duplicates_within_one_run_cannot_create_quorum(self):
        obj = Box()
        labels, info = vote([[obj, obj], [obj], [obj]], [[obj], [obj], []], [[]] * 3)
        self.assertEqual(labels, [])
        self.assertEqual([item['votes'] for item in info['rejected']], [5])
        labels, info = vote([[obj, obj], [obj], [obj]], [[obj]] * 3, [[]] * 3)
        self.assertEqual((len(labels), info['support'], info['signals']), (1, [6], []))

    def test_matching_uses_fixed_reference_and_is_model_order_invariant(self):
        groups = [[[Box(box=(x, 10., x + 40, 50.))]] * 3 for x in (10., 14., 18.)]
        expected = vote(*groups)
        self.assertEqual(expected[1]['support'], [6])
        self.assertEqual([item['votes'] for item in expected[1]['rejected']], [3])
        for order in permutations(groups):
            self.assertEqual(vote(*order), expected)

    def test_coincident_class_disagreement_and_weak_localization(self):
        left = Box()
        for competing in (replace(left, class_id=1), replace(left, box=(18., 10., 58., 50.))):
            labels, info = vote([[left]] * 2, [[competing]] * 2)
            self.assertEqual((len(labels), info['support']), (2, [2, 2]))
            self.assertIn('disagreement', info['signals'])

    def test_crowded_output_fails_explicitly_before_unbounded_edge_allocation(self):
        crowded = [Box(box=(10. + i / 10, 10., 50., 50.)) for i in range(3)]
        with patch('annotation_evidence._MAX_ASSOCIATION_EDGES', 2):
            with self.assertRaisesRegex(ValueError, 'Too many overlapping'):
                vote([crowded] * 2, [crowded] * 2)

    def test_only_valid_masks_can_contribute(self):
        broken = Box(mask_coefficients=[1.])
        good = replace(broken, polygon=[(10., 10.), (40., 10.), (40., 40.)])
        labels, info = vote([[broken]] * 3, [[Box()]] * 3, [[]] * 3)
        self.assertEqual(labels, [])
        self.assertCountEqual([box['votes'] for box in info['rejected']], [0, 3])
        labels, info = vote([[good]] * 3, [[Box()]] * 3, [[]] * 3)
        self.assertEqual(labels[0].polygon, good.polygon)
        self.assertEqual(info['support'], [6])
        self.assertIn('uncertain', info['signals'])

    def test_empty_and_incomplete_jobs(self):
        self.assertIn('uncertain', vote([[], []], [[], []])[1]['signals'])
        for models in ((), ([],), ([[]], [[], []]), ([[], []], [[], []], [[], []])):
            with self.assertRaises(ValueError):
                vote(*models)

    def test_provisional_export_validates_support_and_content(self):
        image_hash, data = '4' * 64, b'0 .1 .1 .1 .1\n'
        labels, info = vote([[Box()]] * 3, [[Box()]] * 3, [[]] * 3)
        self.assertEqual(len(labels), 1)
        info.update(content_approval(image_hash, data))
        self.assertTrue(stable_positive(info, data, 1))
        self.assertFalse(stable_positive(info, data + b'\n', 1))
        for changes in (
            {'support': [5]}, {'support': [True]}, {'support': [10]}, {'required': 2},
            {'signals': ['uncertain']}, {'rejected': [{}]}, {'runs': False}, {'mode': 'model-vote'},
            {'support': []}, {'models': 0}, {'runs': 2},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(stable_positive(dict(info, **changes), data, 1))

    def test_many_runs_associate_without_rescanning_all_previous_votes(self):
        # A linear number of IoU calculations suffices for a single jittering object.
        from annotation_labels import overlap
        views = [[Box(box=(10. + (i % 32) / 20, 10., 50., 50.))] for i in range(801)]
        with patch('annotation_evidence.overlap', wraps=overlap) as measured:
            labels, info = vote(views, views, views)
        self.assertEqual((len(labels), info['support']), (1, [2403]))
        self.assertLessEqual(measured.call_count, 3 * len(views))

    def test_one_model_preserves_review_policy_including_long_runs(self):
        box = Box()
        self.assertEqual(vote([[box]])[1], {'signals': ['uncertain'], 'views': 1, 'support': [1]})
        labels, info = vote([[box]] * 101)
        self.assertEqual(labels, [box])
        info.update(content_approval('0' * 64, b'row'))
        self.assertTrue(stable_positive(info, b'row', 1))


if __name__ == '__main__':
    unittest.main()
