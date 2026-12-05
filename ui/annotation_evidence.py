"""Associate multi-view detections and keep their support for dataset review."""

from dataclasses import replace
from itertools import combinations
from math import isfinite
from statistics import mean, median

from annotation_labels import overlap, polygon_valid
from annotation_review import effective_runs_per_model, required_run_votes

# A dense end-to-end detection head can supply every possible pair as a
# match. Keep the tuples, indices, scores and sort scratch within 128 MiB.
_MAX_ASSOCIATION_EDGES = 128 * 1024**2 // 192


def representative(cluster):
    return tuple(float(median(item.box[axis] for item in cluster)) for axis in range(4))


def polygon_exportable(polygon, source_size):
    """Validate the rounded, normalized geometry that YOLO will read."""
    width, height = source_size
    if any(not (isfinite(x) and isfinite(y)) for x, y in polygon):
        return False
    return polygon_valid(
        [(round(x / width, 6), round(y / height, 6)) for x, y in polygon],
        simple=False,
    )


def _associate(views, match_iou, *, fixed_reference=False):
    """Each view can contribute at most one observation per cluster."""
    clusters, centers = [], []
    for view in views:
        candidates = sorted(view, key=lambda item: item.score, reverse=True)
        if not candidates:
            continue
        edges = []
        by_class = {}
        for index, candidate in enumerate(candidates):
            by_class.setdefault(candidate.class_id, []).append((index, candidate))
        for cluster_index, (cluster, box) in enumerate(zip(clusters, centers)):
            for index, candidate in by_class.get(cluster[0].class_id, ()):
                score = overlap(candidate.box, box)
                if score >= match_iou:
                    if len(edges) >= _MAX_ASSOCIATION_EDGES:
                        raise ValueError('Too many overlapping annotation boxes to match in memory. '
                                         'Raise the detection confidence or box-overlap threshold.')
                    edges.append((-score, -float(candidate.score), cluster_index, index))
        matched_clusters, matched_candidates = set(), set()
        edges.sort()
        for _, _, cluster_index, index in edges:
            if cluster_index in matched_clusters or index in matched_candidates:
                continue
            cluster = clusters[cluster_index]
            candidate = candidates[index]
            cluster.append(candidate)
            if not fixed_reference and len(views) <= 10:
                centers[cluster_index] = representative(cluster)
            elif not fixed_reference:
                # Long jobs can have thousands of observations of one object.
                # Match against a running center; calculate final medians once.
                centers[cluster_index] = tuple(
                    center + (value - center) / len(cluster)
                    for center, value in zip(centers[cluster_index], candidate.box)
                )
            matched_clusters.add(cluster_index)
            matched_candidates.add(index)
        for index, item in enumerate(candidates):
            if index not in matched_candidates:
                clusters.append([item])
                centers.append(item.box)
    return clusters


def _consistent_boxes(cluster, threshold):
    boxes = list(dict.fromkeys(tuple(item.box) for item in cluster))
    if len(boxes) < 2:
        return True
    xs, ys, rights, bottoms = zip(*boxes)
    outer = (min(xs), min(ys), max(rights), max(bottoms))
    inner = (max(xs), max(ys), min(rights), min(bottoms))
    # Common intersection / enclosing area lower-bounds every pair's IoU.
    if overlap(inner, outer) >= threshold:
        return True
    if len(cluster) > 10:
        # Larger jobs extend the original 1–10 view workflow. Every vote has
        # to overlap the reported box without an all-pairs comparison.
        reference = representative(cluster)
        return all(overlap(reference, box) >= threshold for box in boxes)
    return all(overlap(left, right) >= threshold for left, right in combinations(boxes, 2))


def merge_views(views, agreement_iou, *, source_size, match_iou=.5):
    """Keep candidates from any view. Strict agreement only controls stability."""
    if not views or not 0 < agreement_iou < 1 or not 0 < match_iou < 1:
        raise ValueError('Invalid annotation agreement configuration.')
    clusters = _associate(views, min(match_iou, agreement_iou))

    suggestions, support = [], []
    disagreement = False
    uncertain = len(views) < 2 or not clusters
    for cluster in clusters:
        support.append(len(cluster))
        stable = len(cluster) == len(views) and _consistent_boxes(cluster, agreement_iou)
        disagreement |= not stable
        uncertain |= not stable
        score = float(mean(item.score for item in cluster))
        if any(item.mask_coefficients is not None for item in cluster):
            # Box agreement does not establish agreement of the mask geometry.
            uncertain = True
            valid = [item for item in cluster if polygon_exportable(item.polygon, source_size)]
            if valid:
                suggestions.append(replace(max(valid, key=lambda item: item.score), score=score))
        else:
            best = max(cluster, key=lambda item: item.score)
            suggestions.append(replace(best, box=representative(cluster), score=score))
    signals = (['disagreement'] if disagreement else []) + (['uncertain'] if uncertain else [])
    return suggestions, {'signals': signals, 'views': len(views), 'support': support}


def _candidate_key(item):
    return (-item.score, item.class_id, tuple(item.box), tuple(map(tuple, item.polygon)))


def _fuse(cluster):
    score = float(mean(item.score for item in cluster))
    masks = [item for item in cluster if item.mask_coefficients is not None]
    if masks:
        # A box vote cannot supply an outline. Keep a real, validated polygon.
        return replace(min(masks, key=_candidate_key), score=score)
    return replace(min(cluster, key=_candidate_key), box=representative(cluster), score=score)


def _review_box(item, votes):
    return {'class_id': int(item.class_id), 'box': list(map(float, item.box)), 'votes': votes}


def merge_model_views(model_views, agreement_iou, *, source_size):
    """Each completed (model, run) casts at most one vote for each source object."""
    if (not model_views or not model_views[0] or not 0 < agreement_iou < 1
            or any(len(views) != len(model_views[0]) for views in model_views)):
        raise ValueError('Each annotation model must finish the same number of runs.')
    models, runs = len(model_views), len(model_views[0])
    if runs < effective_runs_per_model(models, runs):
        raise ValueError(f'{models} models require at least {models} runs per model.')
    if models == 1:
        return merge_views(model_views[0], agreement_iou, source_size=source_size)

    views, invalid_masks = [], set()
    uncertain = False
    for runs_for_model in model_views:
        for run in runs_for_model:
            valid = {}
            for item in run:
                if item.mask_coefficients is not None:
                    uncertain = True  # Votes on a box do not validate its outline.
                    if not polygon_exportable(item.polygon, source_size):
                        invalid_masks.add((int(item.class_id), tuple(map(float, item.box))))
                        continue
                # Some end-to-end models return the same row twice. Keep one
                # valid outline (or the strongest box) for this run's vote.
                key = (item.class_id, tuple(item.box))
                previous = valid.get(key)
                if (previous is None or
                    (item.mask_coefficients is None, _candidate_key(item))
                    < (previous.mask_coefficients is None, _candidate_key(previous))):
                    valid[key] = item
            if valid:
                views.append(sorted(valid.values(), key=_candidate_key))

    # Anchor matching in source space. An unchanged reference prevents drift
    # and avoids comparing each incoming vote to every previous run. Sort by
    # the predictions so changing the model picker order does not affect ties.
    views.sort(key=lambda view: tuple(_candidate_key(item) for item in view))
    rejected = [{'class_id': cls, 'box': list(box), 'votes': 0} for cls, box in invalid_masks]
    total, quorum = models * runs, required_run_votes(models, runs)
    accepted = []
    for cluster in _associate(views, agreement_iou, fixed_reference=True):
        candidate = _fuse(cluster)
        votes = len(cluster)
        if votes >= quorum:
            accepted.append((candidate, votes))
        else:
            rejected.append(_review_box(candidate, votes))
    accepted.sort(key=lambda entry: _candidate_key(entry[0]))
    rejected.sort(key=lambda entry: (entry['class_id'], entry['box'], entry['votes']))
    disagreement = bool(rejected)
    # Surface competing class labels or competing boundaries of a likely object.
    if not disagreement and any(votes < total for _, votes in accepted):
        disagreement = any(
            min(left_votes, right_votes) < total and overlap(left.box, right.box) >= (
                agreement_iou if left.class_id != right.class_id else min(.5, agreement_iou)
            )
            for (left, left_votes), (right, right_votes) in combinations(accepted, 2)
        )
    signals = (['disagreement'] if disagreement else []) + (
        ['uncertain'] if disagreement or uncertain or not accepted else []
    )
    return [item for item, _ in accepted], {
        'mode': 'pass-vote', 'models': models, 'runs': runs,
        'required': quorum, 'support': [votes for _, votes in accepted],
        'rejected': rejected, 'signals': signals,
    }
