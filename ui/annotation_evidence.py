"""Associate multi-view detections and keep their support for dataset review."""

from dataclasses import replace
from math import isfinite
from statistics import mean, median

from annotation_labels import overlap, polygon_valid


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


def merge_views(views, agreement_iou, *, source_size, match_iou=.5):
    """Keep candidates from any view. Strict agreement only controls stability."""
    if not views or not 0 < agreement_iou < 1 or not 0 < match_iou < 1:
        raise ValueError('Invalid annotation agreement configuration.')
    match_iou = min(match_iou, agreement_iou)
    clusters = []
    for view in views:
        candidates = sorted(view, key=lambda item: item.score, reverse=True)
        edges = []
        for cluster_index, cluster in enumerate(clusters):
            box = representative(cluster)
            for index, candidate in enumerate(candidates):
                if candidate.class_id == cluster[0].class_id:
                    score = overlap(candidate.box, box)
                    if score >= match_iou:
                        edges.append((-score, -float(candidate.score), cluster_index, index))
        matched_clusters, matched_candidates = set(), set()
        for _, _, cluster_index, index in sorted(edges):
            if cluster_index in matched_clusters or index in matched_candidates:
                continue
            clusters[cluster_index].append(candidates[index])
            matched_clusters.add(cluster_index)
            matched_candidates.add(index)
        clusters.extend([item] for index, item in enumerate(candidates) if index not in matched_candidates)

    suggestions, support = [], []
    disagreement = False
    uncertain = len(views) < 2 or not clusters
    for cluster in clusters:
        support.append(len(cluster))
        stable = len(cluster) == len(views) and all(
            overlap(left.box, right.box) >= agreement_iou
            for index, left in enumerate(cluster) for right in cluster[index + 1:]
        )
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
