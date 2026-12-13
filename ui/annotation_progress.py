"""Local annotation progress and diagnostics."""
import math
import time

STAGES = {
    'initializing': 'Initializing annotation model',
    'annotating': 'Annotating images',
}
COUNTS = ('current', 'total', 'pass_current', 'passes')


def bounded(value, limit=10**12):
    return type(value) in (int,float) and math.isfinite(value) and 0 <= value <= limit

def stage_text(center,payload):
    stage=payload.get('stage')
    if type(stage) is not str or stage not in STAGES:return None
    if any(k in payload and (type(payload[k]) is not int or not bounded(payload[k])) for k in COUNTS):return None
    fields={k:int(payload[k]) for k in COUNTS if bounded(payload.get(k))}
    text=center.t(STAGES[stage])
    if fields.get('total'):
        text+=' · '+str(min(fields.get('current',0),fields['total']))+'/'+str(fields['total'])
    if fields.get('passes'):
        text+=' · '+center.tf('Pass {current}/{total}',current=fields.get('pass_current',0),total=fields['passes'])
    return text

def show_stage(center, payload):
    text=stage_text(center,payload)
    if text is None:return
    worker=getattr(center,'_dataset_worker',None)
    center.dataset_worker_status.setText(text)
    if worker is None:return
    now=time.monotonic();previous=worker.property('vaporlock_progress_stage')
    count=tuple(payload.get(k,0) for k in COUNTS)
    if previous!=payload['stage']:
        worker.setProperty('vaporlock_progress_stage',payload['stage'])
    changed=worker.property('vaporlock_progress_counts')!=list(count)
    if changed:
        worker.setProperty('vaporlock_progress_counts',list(count))
    last=worker.property('vaporlock_last_progress_log') or 0.
    final=bounded(payload.get('current')) and payload.get('current')==payload.get('total') and payload.get('total',0)>0
    if previous!=payload['stage'] or now-last>=2 or final and changed:
        worker.setProperty('vaporlock_last_progress_log',now)
        elapsed=round(now-(worker.property('vaporlock_started_at') or now),1)
        center.log('INFO',center.tf('Dataset task: {status} · {seconds}s elapsed.',status=text,seconds=elapsed))

def show_timing(center, payload):
    timing=payload.get('timing')
    if type(timing) is not dict:return
    keys=('load_ms','preprocess_ms','inference_ms','postprocess_ms','consensus_ms')
    if any(not bounded(timing.get(k)) for k in keys):return
    worker=getattr(center,'_dataset_worker',None)
    if worker is None:return
    now=time.monotonic();last=worker.property('vaporlock_last_timing_log') or 0.
    if now-last<2 and payload.get('current')!=payload.get('total'):return
    worker.setProperty('vaporlock_last_timing_log',now)
    center.log('INFO',center.tf('Annotation timing (ms): read {read}, prepare {prepare}, inference {inference}, decode {decode}, agreement {agreement}.',
        read=round(timing['load_ms']),prepare=round(timing['preprocess_ms']),inference=round(timing['inference_ms']),
        decode=round(timing['postprocess_ms']),agreement=round(timing['consensus_ms'])))
