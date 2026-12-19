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
sys.path.insert(0, str(Path('ui').resolve()))
data, identity, report = sys.argv[1:]
sys.modules['product_build'] = types.SimpleNamespace(EDITION='premium', PRODUCT_VERSION='2.0.9+1',
    VLUI_RESOURCE_MANIFEST_SHA256=identity)
sys._MEIPASS = data
sys.frozen = True
app = Path(data).parent
sys.executable = str(app/'VaporLockControlCenter.exe')
sys.argv[:] = [sys.executable, '--verify-qt-startup', report]
import vapor_lock_gui as gui
gui.main()
assert not any(name.startswith(('PySide6.QtWeb','vlui_qt_host')) for name in sys.modules)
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

    def test_single_numpy_library_per_component(self):
        name = 'libscipy_openblas64_-abcd.dll'
        builder.verify_numpy_layout(['numpy.libs/'+name])
        with self.assertRaisesRegex(RuntimeError,'Duplicate OpenBLAS'):
            builder.verify_numpy_layout(['numpy.libs\\'+name,name.upper()])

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

    def test_member_paths_never_escape_or_alias(self):
        for path in ('../private','ui/../secret','C:/private','ui\\x','/private','ui//x','ui/CON','ui/x.'):
            with self.subTest(path=path),self.assertRaises(ValueError):builder.relative(path)
    @unittest.skipUnless(os.name=='nt','Windows job')
    def test_owned_build_process_is_assigned_and_reports_failure(self):
        with fixture() as temporary:
            result=builder.owned_run([sys.executable,'-I','-S','-c','print(1)'],temporary/'ok.log',timeout=30)
            self.assertEqual((result['exitCode'],(temporary/'ok.log').read_text().strip()),(0,'1'))
            with self.assertRaisesRegex(RuntimeError,'Owned build/probe failed'):
                builder.owned_run([sys.executable,'-I','-S','-c','raise SystemExit(3)'],temporary/'bad.log',timeout=30)
    def test_stage_needs_only_the_checkout(self):
        with fixture() as temporary:
            builder.stage(temporary)
            plan=json.loads((temporary/'stage.json').read_bytes())
            self.assertEqual(plan['version'],(ROOT/'product_version.txt').read_text().strip())
            self.assertIn('ui/vapor_lock_gui.py',plan['sources'])
            self.assertEqual(list((temporary/'package').rglob('*.*')),[])
    def test_copy_rejects_wrong_original_or_modified_bytes(self):
        with fixture() as temporary:
            source=temporary/'in';source.write_bytes(b'expected');identity=builder.record(source)
            builder.copy_verified(source,temporary/'copy',identity)
            self.assertEqual((temporary/'copy').read_bytes(),b'expected')
            source.write_bytes(b'changed!')
            with self.assertRaises(RuntimeError):builder.copy_verified(source,temporary/'never-created',identity)
            self.assertFalse((temporary/'never-created').exists())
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
            worker='ui/acceleration_install.py';gui='ui/localization.py'
            builder.write(temporary/'stage.json',{'sources':{worker:builder.record(ROOT/worker)}})
            builder.write(temporary/'gui-plan.json',{'sources':{gui:builder.record(ROOT/gui)}})
            for phase,source,name in (('VaporLockAccelerationSetup','source',worker),('VaporLockControlCenter','gui-source',gui)):
                folder=temporary/phase/'work';folder.mkdir(parents=True)
                (folder/'Analysis-00.toc').write_text(repr([(str(temporary/source/Path(name).name),'PYMODULE')]))
            result=builder.component_sources(temporary)
            self.assertEqual(len(result),2)
            self.assertIn(gui,result['VaporLockControlCenter/work/Analysis-00.toc'])
            self.assertIn(worker,result['VaporLockAccelerationSetup/work/Analysis-00.toc'])

    def test_frozen_source_snapshot_has_no_retired_enforcement(self):
        with fixture() as temporary:
            sources=builder.source_snapshot(temporary/'source')
            self.assertGreater(len(sources),100)
            for name in builder.RETIRED:self.assertFalse((temporary/'source'/(name+'.py')).exists())
if __name__=='__main__':unittest.main()
