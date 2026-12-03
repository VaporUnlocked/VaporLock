"""Bounded, credential-free measurements tied to one actual engine run."""
import math
from copy import deepcopy
from datetime import datetime

CAPTURE_SOURCES = {
    'desktop': 'Desktop display',
    'window': 'Selected window',
    'video-device': 'Capture card or camera',
    'video-file': 'Video file',
}
CAPTURE_BACKENDS = {
    'none': 'Waiting for frames',
    'dxgi': 'DXGI Desktop Duplication',
    'gdi': 'GDI screen capture',
    'window': 'Windows Graphics Capture',
    'wgc': 'Windows Graphics Capture',
    'video-device': 'Media Foundation',
    'video-file': 'Media Foundation',
}
CAPTURE_RECOVERY_REASONS = {
    'none': 'No recovery',
    'dxgi-startup-snapshot': 'GDI startup snapshot while waiting for DXGI',
    'dxgi-unavailable': 'DXGI unavailable',
    'dxgi-release-failed': 'DXGI could not release the previous frame',
    'dxgi-timeout': 'DXGI timed out waiting for a desktop update',
    'dxgi-access-lost': 'DXGI lost access to the desktop',
    'dxgi-acquire-failed': 'DXGI could not acquire a desktop frame',
    'dxgi-no-image-update': 'DXGI reported no desktop image update',
    'dxgi-stale-presentation': 'DXGI reported an old desktop frame',
    'dxgi-stalled-after-masked-frame': 'DXGI stopped updating after a masked frame',
}
CAPTURE_TEXT_METRICS = {
    'capture_source': CAPTURE_SOURCES,
    'capture_backend': CAPTURE_BACKENDS,
    'capture_recovery_reason': CAPTURE_RECOVERY_REASONS,
}

TRT_NATIVE_REPLAY_LABELS = {
    'off': 'TensorRT RTX native replay off',
    'warming': 'TensorRT RTX native replay warming up',
    'enabled': 'TensorRT RTX native replay enabled (runtime managed)',
    'fallback': 'TensorRT RTX using standard inference (native replay unavailable)',
}

METRICS = frozenset({
    'capture_wall_ms','capture_acquire_ms','capture_config_retired_total','cloud_fresh_capture_pacing',
    'fps','capture_fps','inference_fps','output_fps','capture_ms','inference_ms','preprocess_ms',
    'model_ms','postprocess_ms','tracking_ms','capture_total','inference_total',
    'synthetic_inference_total','inference_explicit_skip_total','inference_rate_limited_total',
    'capture_no_fresh_poll_total','detections','tracks','selected_track','selected_class',
    'selected_missed','output_active','output_reason','output_transport','output_sent_total',
    'output_failed_total','output_observation_age_ms','observe_only','motion_compensation_active',
    'event_action_reason','configured_capture_fps','configured_inference_fps',
    'configured_frame_skip','capture_width','capture_height','uptime_seconds',
    'model_input_width','model_input_height','model_input_resized',
    'inference_obsolete_total','high_resolution_pacing',
    *CAPTURE_TEXT_METRICS, 'capture_recovery_probes',
    'capture_recovery_transitions','capture_dxgi_timeouts','capture_dxgi_frames',
    'capture_dxgi_coalesced_frames','capture_dxgi_update_fps','capture_dxgi_coalesced_fps',
    'cuda_graph_replay_active','trt_native_graph_requested','trt_native_graph_status',
})
STAGES = ('capture','preprocess','model','postprocess','tracking','loop_interval',
          'observation_interval','completion_interval','observation_age')
OPTIONAL_STAGES = ('capture_wall','capture_acquire','capture_dxgi_readback','capture_dxgi_cpu_copy','capture_rate_wait',
                   'capture_rate_overshoot','post_tracking_work','cloud_round_trip','cloud_native_decode',
                   'cloud_worker_prediction','cloud_result_preparation','cloud_transport')
VALUES = ('mean_ms','p50_ms','p95_ms','p99_ms','max_ms')

def capture_label(key, value):
    return CAPTURE_TEXT_METRICS[key].get(value) if type(value) is str else None

WGC_MIN_UPDATE_INTERVAL_MS = 'capture_wgc_min_update_interval_ms'
WGC_STAGES = ('capture_wgc_dequeue', 'capture_wgc_readback', 'capture_wgc_cpu_copy')

def is_window_capture(data):
    return data.get('capture_source') == 'window' and data.get('capture_backend') in ('window', 'wgc')

def capture_transport_metrics(data):
    result = {}
    for key in ('gpu_capture_requested', 'gpu_capture_active'):
        if type(data.get(key)) is bool:
            result[key] = data[key]
    count = data.get('gpu_capture_frames')
    if type(count) is int and 0 <= count <= 2**53-1:
        result['gpu_capture_frames'] = count
    if is_window_capture(data):
        if WGC_MIN_UPDATE_INTERVAL_MS in data:
            interval = data[WGC_MIN_UPDATE_INTERVAL_MS]
            if interval is None or (type(interval) in (int, float) and 0 <= interval <= 2**53-1):
                result[WGC_MIN_UPDATE_INTERVAL_MS] = interval
        for key in ('capture_wgc_discarded_frames', 'capture_wgc_acquired_frames',
                    'capture_wgc_replaced_frames', 'capture_wgc_retired_frames'):
            count = data.get(key)
            if type(count) is int and 0 <= count <= 2**53-1:
                result[key] = count
        rate = data.get('capture_wgc_acquisition_fps')
        if type(rate) in (float, int) and 0 <= rate <= 2**53-1:
            result['capture_wgc_acquisition_fps'] = rate
    return result

def timing_summary(value, *, window_capture=False):
    if (type(value) is not dict or type(value.get('schema_version')) is not int or value.get('schema_version') != 1
            or value.get('scope') != 'session-after-2s' or value.get('bucket_ms') != .25):
        return None
    result = dict(schema_version=1,scope='session-after-2s',bucket_ms=.25)
    if value.get('percentiles') == 'bucket-upper-bound' and value.get('overflow_from_ms') == 127.75:
        result.update(percentiles='bucket-upper-bound',overflow_from_ms=127.75)
    optional = (*OPTIONAL_STAGES, *WGC_STAGES) if window_capture else OPTIONAL_STAGES
    for stage in (*STAGES,*(name for name in optional if name in value)):
        item=value.get(stage)
        if type(item) is not dict or type(item.get('count')) is not int or not 0 <= item['count'] <= 2**53-1:
            return None
        if any(type(item.get(k)) not in (int,float) or not 0 <= item[k] <= 86400000
               or not math.isfinite(item[k]) for k in VALUES):
            return None
        if not item['p50_ms'] <= item['p95_ms'] <= item['p99_ms'] <= item['max_ms']:
            return None
        result[stage] = {k:item[k] for k in ('count',*VALUES)}
        overflow=item.get('overflow_count')
        if type(overflow) is int and 0 <= overflow <= item['count']:
            result[stage]['overflow_count']=overflow
    return result

class SessionReportCache:
    def __init__(self):
        self.reset()

    def reset(self):
        self.metrics = {}
        self.context = {}

    def record(self, data, provider, generation):
        if type(data) is not dict or provider not in ('cpu','dml','cuda','trt') or type(generation) is not int:
            return
        metrics = capture_transport_metrics(data)
        for key in METRICS:
            value=data.get(key)
            if key in CAPTURE_TEXT_METRICS:
                if type(value) is str and value in CAPTURE_TEXT_METRICS[key]:
                    metrics[key] = value
            elif type(value) in (int,float) and abs(value) <= 2**53-1 and math.isfinite(value):
                metrics[key]=value
            elif type(value) is bool:
                metrics[key]=value
            elif type(value) is str and len(value) <= 128 and all(ord(c)>=32 for c in value):
                metrics[key]=value
        timing=timing_summary(data.get('timing'), window_capture=is_window_capture(data))
        if timing is not None:metrics['timing']=timing
        device=data.get('inference_device')
        if type(device) is str and len(device)<=128 and all(ord(c)>=32 for c in device):
            metrics['inference_device']=device
        self.metrics=metrics
        self.context=dict(provider=provider,generation=generation,
            received_at=datetime.now().astimezone().isoformat(timespec='milliseconds'))

    def snapshot(self):
        return deepcopy(dict(context=self.context,metrics=self.metrics))
