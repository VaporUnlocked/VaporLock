"""Settings and worker arguments for annotation model selection."""
from pathlib import Path


MODEL_FIELDS = ('dataset_annotation_additional_models', 'ultralytics_annotation_additional_models')
RUN_FIELDS = ('dataset_annotation_passes', 'ultralytics_annotation_passes')
MAX_RUNS = 1_000_000


def validate_additional_models(values):
    if (type(values) is not list or len(values) > 128 or any(
            type(value) is not str or not value or len(value) > 32768
            or any(ord(c) < 32 for c in value) or Path(value).suffix.lower() != '.onnx'
            for value in values)):
        raise ValueError('Additional annotation models must be a list of ONNX file paths (up to 128).')
    return values


def model_paths(settings, prefix):
    """Keep the primary first, counting any repeated file path only once."""
    from vapor_lock_gui import resolve_product_path
    primary = getattr(settings, prefix + '_annotation_model') or settings.model_path
    extras = getattr(settings, prefix + '_annotation_additional_models', [])
    return list(dict.fromkeys(resolve_product_path(path) for path in [primary, *extras] if path))


def model_arguments(paths, digests=None):
    if not paths:
        raise ValueError('Choose at least one ONNX annotation model.')
    for path in paths:
        if path.suffix.lower() != '.onnx' or not path.is_file():
            raise ValueError(f'Choose an available ONNX annotation model in place of {path.name}.')
    arguments = ['--model', str(paths[0])]
    for path in paths[1:]:
        arguments.extend(['--additional-model', str(path)])
    if digests is not None:
        if len(digests) != len(paths):
            raise ValueError('The selected annotation models changed. Refresh the preview.')
        arguments.extend(['--expected-model-sha256', digests[0]])
        for digest in digests[1:]:
            arguments.extend(['--expected-additional-model-sha256', digest])
    return arguments


def annotation_run_summary(center, prefix, model_count):
    from annotation_review import effective_runs_per_model, required_run_votes
    if not model_count:
        return center.t('Choose at least one ONNX model.')
    requested = getattr(center.settings, prefix + '_annotation_passes')
    runs = effective_runs_per_model(model_count, requested)
    total = model_count * runs
    lines = [center.tf('{models} models × {runs} runs = {total} inferences per image.',
                       models=model_count, runs=runs, total=total)]
    if model_count > 1:
        lines.append(center.tf('Each box needs agreement in {required} of {total} runs.',
                               required=required_run_votes(model_count, runs), total=total))
        if runs != requested:
            lines.append(center.tf('Using the minimum of {runs} runs per model for this selection (requested {requested}).',
                                   runs=runs, requested=requested))
    return '\n'.join(lines)
