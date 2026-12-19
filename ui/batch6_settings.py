"""Closed settings for inference device selection."""
DEVICE_FIELDS = ('inference_dml_device', 'inference_cuda_device', 'inference_trt_device')
FIELDS = DEVICE_FIELDS


def validate(values):
    for key in DEVICE_FIELDS:
        value = values.get(key, -1)
        if type(value) is not int or not -1 <= value < 64:
            raise ValueError('Invalid inference GPU index')


def device_for(settings, provider):
    validate(vars(settings))
    return getattr(settings, 'inference_' + provider + '_device') if provider in ('dml', 'cuda', 'trt') else -1
