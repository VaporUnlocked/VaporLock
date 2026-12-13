from pathlib import Path
from contextlib import contextmanager
import importlib.util,json,tempfile,unittest,uuid
import os, subprocess, sys
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('community_bundle',ROOT/'tools/build_community_bundle.py');builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
@contextmanager
def fixture():
    parent=ROOT/'build'/('community-bundle-tests-'+uuid.uuid4().hex[:10]);parent.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=parent) as name:yield Path(name)
class BundleTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt' and importlib.util.find_spec('PySide6'), 'Windows Qt startup')
    def test_native_startup_without_browser_or_addons(self):
        # Use a second process so that all resource paths are resolved from
        # the staged layout on the first import, as in a portable launch.
        with fixture() as temporary:
            data = temporary/'app/_internal'
            digest = builder.stage_resources(data)
            report = temporary/'qt.json'
            code = """
import sys,types
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path('ui').resolve()))
data, identity, report = sys.argv[1:]
sys.modules['product_build'] = types.SimpleNamespace(EDITION='premium', PRODUCT_VERSION='2.0.8',
    CLOUD_ROLE='gui', CLOUD_STARTUP_SHA256='a'*64, VLUI_RESOURCE_MANIFEST_SHA256=identity)
sys._MEIPASS = data
sys.frozen = True
app = Path(data).parent
sys.executable = str(app/'VaporLockControlCenter.exe')
sys.argv[:] = [sys.executable, '--verify-qt-startup', report]
import vapor_lock_gui as gui
gui.main()
assert not any(name.startswith(('PySide6.QtWeb','vlui_qt_host')) for name in sys.modules)
import cloud_dependencies as cloud
from cloud_contract import CloudInputError
assert cloud.training_runtimes() == (False, False)
assert not any(cloud.ready_for(k) for k in ('cuda','cpu','dml'))
for annotation in (True,False):
    try:
        cloud.command(annotation=annotation)
    except CloudInputError as exc:
        assert 'Cloud-Tools-Addon' in str(exc)
    else:
        raise AssertionError('Missing .cloud tools were admitted')
assert 'Cloud-CUDA-Addon' in cloud.training_install_help('train-cuda')
desk = types.SimpleNamespace()
desk.dataset_worker_command = lambda provider: gui.ControlCenter.dataset_worker_command(desk,provider)
assert desk.dataset_worker_command('cuda') is None
with patch('api_jobs.admission',return_value=True), patch.object(gui.QMessageBox,'warning') as warning:
    assert gui.ControlCenter.start_dataset_worker(desk,['--provider','cuda']) is False
    assert 'VaporLock-2.0.8-Annotation-CUDA-Addon.zip' in warning.call_args.args[-1]
cpu = app/'VaporLockDatasetTools.exe'
cuda = app/'VaporLockDatasetCuda.exe'
cpu.write_bytes(b'inert')
assert all(desk.dataset_worker_command(k) == (str(cpu),[]) for k in ('cpu','directml','auto'))
assert desk.dataset_worker_command('cuda') is None
cuda.write_bytes(b'inert')
assert desk.dataset_worker_command('cuda') == (str(cuda),[])
assert not (app/'cloud').exists()
"""
            completed = subprocess.run([sys.executable,'-I','-B','-c',code,str(data),digest,str(report)],
                cwd=ROOT,env={**os.environ,'QT_QPA_PLATFORM':'windows','LOCALAPPDATA':str(temporary)},
                capture_output=True, timeout=60)
            self.assertEqual(completed.returncode,0,completed.stderr.decode(errors='replace'))
            startup = json.loads(report.read_bytes())
            self.assertTrue(startup['rendered'])
            self.assertEqual(startup['fixed_resources'],25)
            self.assertEqual(startup['native_contracts'],{'contextTypes':72,'baseComponents':49,'components':49})
            self.assertIn('Qt6OpenGLWidgets.dll',startup['modules'])
            self.assertIn('Qt6Svg.dll',startup['modules'])
            self.assertFalse(any('Web' in name for name in startup['modules']))

    def test_annotation_environment_rejects_stale_cuda_and_wrong_wheel(self):
        with fixture() as root:
            info = root/'Lib/site-packages/onnxruntime/capi/build_and_package_info.py'
            info.parent.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError,'-AnnotationCUDA'):
                builder.verify_annotation_environment(root,'onnxruntime-gpu')
            for version, cuda in [('1.24.4','12.0'), (builder.ORT_BASE_VERSION,'12.0'), ('1.24.4','13.0')]:
                info.write_text(f"package_name='onnxruntime-gpu'\n__version__='{version}'\ncuda_version='{cuda}'\n")
                with self.subTest(version=version,cuda=cuda), self.assertRaisesRegex(ValueError,'CUDA 13'):
                    builder.verify_annotation_environment(root,'onnxruntime-gpu')
            info.write_text(f"package_name='onnxruntime-gpu'\n__version__='{builder.ORT_BASE_VERSION}'\ncuda_version='13.0'\n")
            builder.verify_annotation_environment(root,'onnxruntime-gpu')
            with self.assertRaisesRegex(ValueError,'-AnnotationDML'):
                builder.verify_annotation_environment(root,'onnxruntime-directml')

    def test_annotation_package_requires_provider_and_notices(self):
        files = ['onnxruntime/'+n for n in ('LICENSE','ThirdPartyNotices.txt','Privacy.md')]
        files += ['onnxruntime/capi/'+n for n in ('onnxruntime.dll','onnxruntime_providers_shared.dll',
                                                  'onnxruntime_pybind11_state.pyd')]
        for wheel, provider in [('onnxruntime-directml','DirectML.dll'),
                                ('onnxruntime-gpu','onnxruntime_providers_cuda.dll')]:
            complete = files + ['onnxruntime/capi/'+provider]
            builder.verify_annotation_payload(complete,wheel)
            for name in complete:
                with self.subTest(wheel=wheel,missing=name), self.assertRaisesRegex(RuntimeError,'Missing'):
                    builder.verify_annotation_payload(set(complete)-{name},wheel)
            with self.assertRaisesRegex(RuntimeError,'example data'):
                builder.verify_annotation_payload(complete+['onnxruntime/datasets/mul_1.onnx'],wheel)

    def test_single_numpy_library_per_component(self):
        name = 'libscipy_openblas64_-abcd.dll'
        builder.verify_numpy_layout(['numpy.libs/'+name])
        with self.assertRaisesRegex(RuntimeError,'Duplicate OpenBLAS'):
            builder.verify_numpy_layout(['numpy.libs\\'+name,name.upper()])

    def test_dependency_allowlist_excludes_prior_clients_and_customer_state(self):
        rows=[{'path':p,'bytes':0,'sha256':'0'*64} for p in ('app/VaporLockControlCenter.exe','app/VaporLockDatasetTools.exe','models/private.cloud','profiles/default.json','runtime/cloud/cpu/torch/__init__.py','app/cloud/assets/cloud-annotation/LICENSE.txt','server_runtime/key.pem')]
        admitted=builder.dependency_rows({'files':rows})
        self.assertEqual([r['path'] for r in admitted],[rows[4]['path'],rows[5]['path']])
    def test_prior_dependency_manifest_cannot_reintroduce_hosted_packages(self):
        for name in ('runtime/cloud/cpu/ultralytics/__init__.py',
                     'runtime/cloud/dml/ultralytics_platform-1.dist-info/METADATA'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Excluded dependency'):
                builder.dependency_rows({'files':[{'path':name,'bytes':0,'sha256':'0'*64}]})

    def test_qt_staging_preserves_core_desktop_and_web_libraries(self):
        with fixture() as temporary:
            internal = temporary/'bundle/_internal'
            internal.mkdir(parents=True)
            keep = ('Qt6Widgets.dll', 'Qt6Quick.dll', 'Qt6WebEngineCore.dll')
            discard = ('Qt6VirtualKeyboard.dll', 'Qt6VirtualKeyboardSettings.dll',
                       'PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll',
                       'PySide6/qml/QtQuick/VirtualKeyboard/qmldir')
            for name in keep + discard:
                member = internal/name
                member.parent.mkdir(parents=True, exist_ok=True)
                member.write_bytes(b'inert')
            builder.qt_fix(temporary/'bundle', temporary/'environment')
            for name in keep:
                self.assertTrue((internal/name).is_file())
            for name in discard:
                self.assertFalse((internal/name).exists())

    def test_cuda_subset_preserves_verified_runtime_and_rejects_a_bad_donor(self):
        with fixture() as parent:
            source = parent/'original'
            cuda = source/'runtime/cloud/cuda'
            (cuda/'torch/lib').mkdir(parents=True)
            keep = ('torch/lib/cusolver64_12.dll', 'torch/lib/cupti64_2025.3.0.dll',
                    'torch/lib/torch_cuda.dll', 'torch/LICENSE')
            extras = ('torch/lib/cusolverMg64_12.dll', 'torch/lib/nvperf_host.dll')
            for name in keep + extras:
                (cuda/name).write_bytes(name.encode('ascii'))
            expected = builder.inventory(cuda, 'cuda')['sha256']
            rows = [{'path': path.relative_to(source).as_posix(), **builder.record(path)}
                    for path in cuda.rglob('*') if path.is_file()]
            selected, kept = builder.select_cuda_runtime(source, expected, rows)
            self.assertEqual(set(kept), set(keep))
            self.assertEqual(len(selected), len(keep))
            target = parent/'published'
            for row in selected:
                builder.copy_verified(source/row['path'], target/row['path'], row)
            subset = target/'runtime/cloud/cuda'
            digest = builder.inventory(subset, 'cuda')['sha256']
            self.assertEqual(builder.cuda_payload(builder.validate_inventory(subset, digest, 'cuda')), kept)
            plain_rows = [{'path': path.relative_to(target).as_posix(), **builder.record(path)}
                          for path in subset.rglob('*') if path.is_file()]
            self.assertEqual(builder.select_cuda_runtime(target, digest, plain_rows), (plain_rows, None))
            with self.assertRaisesRegex(ValueError, 'manifest differs'):
                builder.select_cuda_runtime(source, expected, [r for r in rows if not r['path'].endswith(keep[0])])
            (cuda/extras[0]).write_bytes(b'altered')
            from cloud_contract import CloudInputError
            with self.assertRaises(CloudInputError):
                builder.select_cuda_runtime(source, expected, rows)

    def test_manifest_paths_never_escape_or_alias(self):
        for path in ('../private','runtime/cloud/cpu/../secret','C:/private','runtime\\cloud\\cpu\\x','/private','runtime/cloud/cpu//x'):
            with self.subTest(path=path),self.assertRaises(ValueError):builder.dependency_rows({'files':[{'path':path}]})
        with self.assertRaises(ValueError):builder.dependency_rows({'files':[{'path':'runtime/cloud/cpu/A','bytes':0,'sha256':'0'*64},{'path':'runtime/cloud/cpu/a','bytes':0,'sha256':'0'*64}]})
    def test_copy_rejects_wrong_original_or_modified_bytes(self):
        with fixture() as temporary:
            source=temporary/'in';source.write_bytes(b'expected');identity=builder.record(source)
            builder.copy_verified(source,temporary/'copy',identity)
            self.assertEqual((temporary/'copy').read_bytes(),b'expected')
            source.write_bytes(b'changed!')
            with self.assertRaises(RuntimeError):builder.copy_verified(source,temporary/'never-created',identity)
            self.assertFalse((temporary/'never-created').exists())
    def test_component_inventory_detects_added_and_modified_files(self):
        with fixture() as temporary:
            (temporary/'module.py').write_text('pass\n');identity=builder.inventory(temporary,'sdk')
            builder.validate_inventory(temporary,identity['sha256'],'sdk')
            (temporary/'module.py').write_text('evil\n')
            with self.assertRaises(Exception):builder.validate_inventory(temporary,identity['sha256'],'sdk')
    def test_resources_package_has_no_server_workspace_dependency(self):
        with fixture() as temporary:
            identity=builder.stage_resources(temporary)
            self.assertEqual(len(identity),64)
            data=json.loads((temporary/'vlui/runtime/resources.json').read_bytes())
            for row in data['resources']:
                self.assertTrue(row['file'].startswith('vlui/payload/'))
                self.assertEqual(builder.record(temporary/row['file']),{k:row[k] for k in ('bytes','sha256')})
    def test_actual_import_audit_uses_separate_gui_snapshot(self):
        with fixture() as temporary:
            worker='ui/cloud_access.py';gui='ui/localization.py'
            builder.write(temporary/'stage.json',{'sources':{worker:builder.record(ROOT/worker)}})
            builder.write(temporary/'gui-plan.json',{'sources':{gui:builder.record(ROOT/gui)}})
            for phase,source,name in (('CloudTools','source',worker),('VaporLockControlCenter','gui-source',gui)):
                folder=temporary/phase/'work';folder.mkdir(parents=True)
                (folder/'Analysis-00.toc').write_text(repr([(str(temporary/source/Path(name).name),'PYMODULE')]))
            result=builder.component_sources(temporary)
            self.assertEqual(len(result),2)
            self.assertIn(gui,result['VaporLockControlCenter/work/Analysis-00.toc'])
            self.assertIn(worker,result['CloudTools/work/Analysis-00.toc'])

    def test_stdlib_zip_canonicalization_preserves_module_bytes(self):
        import zipfile
        with fixture() as temporary:
            for name,order in (('one.zip',('z.pyc','a.pyc')),('two.zip',('a.pyc','z.pyc'))):
                with zipfile.ZipFile(temporary/name,'w') as archive:
                    for member in order:
                        info=zipfile.ZipInfo(member,(1980,1,1,0,0,0));archive.writestr(info,member.encode())
                builder.canonical_base_archive(temporary/name)
            self.assertEqual((temporary/'one.zip').read_bytes(),(temporary/'two.zip').read_bytes())
            with zipfile.ZipFile(temporary/'one.zip') as archive:self.assertEqual(archive.read('z.pyc'),b'z.pyc')

    def test_frozen_source_snapshot_has_no_retired_enforcement(self):
        with fixture() as temporary:
            sources=builder.source_snapshot(temporary/'source')
            self.assertGreater(len(sources),100)
            for name in builder.RETIRED:self.assertFalse((temporary/'source'/(name+'.py')).exists())
if __name__=='__main__':unittest.main()
