"""Opt-in native replay of the original two-class detector on an inert video file."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt' and os.environ.get('VL_DETECTOR_NATIVE_ROOT'),
                     'Set VL_DETECTOR_NATIVE_ROOT to a compiled Windows engine directory.')
class DetectorNativeTests(unittest.TestCase):
    def test_annotation_and_all_native_providers(self):
        import cv2
        import numpy as np
        import onnxruntime as ort
        import torch
        with patch.object(sys, 'path', [str(ROOT/'ui'), *sys.path]), tempfile.TemporaryDirectory() as tmp:
            from dataset_worker import decode, parse_names
            from independent_detector import Detector, export_onnx
            folder = Path(tmp)
            bin_dir = Path(os.environ['VL_DETECTOR_NATIVE_ROOT'])
            torch.manual_seed(10)
            net = Detector(2).eval()
            # Give two feature levels a known winning class, so shape [1,6,N] is unambiguous when decoded.
            with torch.no_grad():
                for index, head in enumerate(net.heads):
                    head[-1].weight.zero_()
                    head[-1].bias.zero_()
                    head[-1].bias[4:].fill_(-10.)
                    if index < 2:
                        head[-1].bias[4+index] = 8.
            avi = folder/'fixture.mp4'
            size = 64
            video = cv2.VideoWriter(str(avi),cv2.VideoWriter_fourcc(*'mp4v'),30.,(size,size))
            self.assertTrue(video.isOpened())
            for i in range(60):
                video.write(np.full((size,size,3),64+i,np.uint8))
            video.release()
            for dynamic in (False, True):
                path = export_onnx(net, folder/f'fixture-{dynamic}.onnx',['circle','square'],size,dynamic)
                session = ort.InferenceSession(str(path),providers=['CPUExecutionProvider'])
                names = parse_names(session)
                self.assertEqual(names, ['circle','square'])
                metadata = session.get_modelmeta().custom_metadata_map
                scored = session.run(None,{'images': np.zeros((1,3,size,size),np.float32)})[0]
                self.assertEqual(scored.shape,(1,6,84))
                decoded = decode(scored, names, .9, .45, 1., 1., 0., 0., size,size,size,size,
                                 output_format='auto', coordinate_units=metadata['coordinate_units'])
                self.assertEqual({d.class_id for d in decoded}, {0,1})
                self.assertTrue(all(d.score > .99 for d in decoded))
                for provider, engine, expected in (('cpu','VaporLock.exe','CPU'),
                                                   ('dml','dml/VaporLockDml.exe','DirectML'),
                                                   ('trt','trt/VaporLockTensorRt.exe','TensorRT RTX')):
                    with self.subTest(dynamic=dynamic, provider=provider):
                        args = [str(bin_dir/engine),'--headless','--observe-only','--no-event-action','--no-preview',
                                '--no-dataset','--provider',provider,'--confidence','.9','--model',str(path),
                                '--video-file',str(avi),'--require-native-pixels','--region','0,0,64,64']
                        inspected = subprocess.run([*args, '--inspect-model'],stdin=subprocess.DEVNULL,cwd=folder,
                                                   capture_output=True,timeout=180)
                        self.assertEqual(inspected.returncode,0,inspected.stdout[-1000:])
                        status = next(json.loads(line)['message'] for line in inspected.stdout.splitlines()
                                      if line.startswith(b'{"type":"model"'))
                        self.assertIn(expected, status)
                        proc = subprocess.run(args,cwd=folder,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                              stderr=subprocess.STDOUT,timeout=180)
                        rows=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith(b'{')]
                        errors=[r for r in rows if r.get('type')=='error']
                        self.assertEqual(proc.returncode,0,errors or proc.stdout[-1000:])
                        self.assertFalse(errors,errors)
                        stats = [r for r in rows if r.get('inference_total',0) > 0]
                        self.assertTrue(stats,proc.stdout[-1000:])
                        last = stats[-1]
                        self.assertEqual(last.get('synthetic_inference_total'),0)
                        self.assertEqual(last['capture_backend'],'video-file')
                        self.assertEqual(last['output_fps'],0.)
                        self.assertEqual(last['output_sent_total'],0)
                        self.assertGreater(last['detections'],0)
                        if provider!='cpu':
                            self.assertTrue(last['inference_device'])
                        print(f'{status}; {last["inference_total"]} inferences; '
                              f'{last["detections"]} detections; device={last["inference_device"] or "CPU"}',flush=True)


if __name__ == '__main__':
    unittest.main()
