"""Local portable-archive checks with generated inert files only."""
import importlib.util
import hashlib
import io
import json
import marshal
from pathlib import Path
import tempfile
import subprocess
import struct
import sys
import unittest
from unittest.mock import patch
import zipfile
import zlib

SPEC=importlib.util.spec_from_file_location('community_package',Path(__file__).resolve().parents[1]/'tools/package_community_release.py')
module=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class PackageTests(unittest.TestCase):
    def test_proving_grounds_distributes_the_current_project_license(self):
        source = Path(__file__).resolve().parents[1]
        suite = source / 'aim-testing-suite'
        terms = (source / 'LICENSE').read_bytes()
        self.assertEqual((suite / 'LICENSE').read_bytes(), terms)
        marker = b'===== VAPORLOCK PERSONAL USE LICENSE =====\n'
        for name in ('BUNDLED_LICENSES.txt', 'LICENSES.txt'):
            with self.subTest(notice=name):
                notice = (suite / name).read_bytes()
                self.assertEqual(notice.count(marker), 1)
                self.assertEqual(notice.partition(marker)[2], terms)

    def test_controller_host_selection_rejects_stale_or_missing_default(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root/'build/controller-host'
            legacy.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, '2.0.8 Xbox One'):
                module.controller_host(root, '2.0.8')
            (legacy/module.CONTROLLER_BUILD).write_text('{"version":"2.0.6"}')
            with self.assertRaisesRegex(ValueError, '2.0.8 Xbox One'):
                module.controller_host(root, '2.0.8')
            self.assertEqual(module.controller_host(root, '2.0.6'), legacy)
            current = root/'build/controller-host-2.0.8'
            current.mkdir()
            self.assertEqual(module.controller_host(root, '2.0.8'), current)
            self.assertEqual(module.controller_host(root, '2.0.8', legacy), legacy)
            with self.assertRaises(ValueError):
                module.controller_files(current, '2.0.8', release=True)

    def test_controller_inventory_requires_a_complete_current_build(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder)
            host = package/'app/controller-host'
            for member in module.CONTROLLER_REQUIRED:
                path = host/member
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'inert data')
            with self.assertRaises(ValueError):
                module.inventory(package, version='2.0.1')
            metadata = {
                'schema_version': 1,
                'version': '2.0.1',
                'files': [
                    {'path': member, 'sha256': module.digest(host/member)}
                    for member in sorted(module.CONTROLLER_REQUIRED)
                ],
            }
            (host/module.CONTROLLER_BUILD).write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(len(module.inventory(package, version='2.0.1')), len(metadata['files']) + 1)
            with self.assertRaisesRegex(ValueError, 'Windows-signed controller packages'):
                module.inventory(package, version='2.0.1', release=True)
            metadata['driver_signing'] = 'local-development'
            (host/module.CONTROLLER_BUILD).write_text(json.dumps(metadata), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Windows-signed controller packages'):
                module.inventory(package, version='2.0.1', release=True)
            metadata['driver_signing'] = 'windows-signed'
            (host/module.CONTROLLER_BUILD).write_text(json.dumps(metadata), encoding='utf-8')
            self.assertEqual(len(module.inventory(package, version='2.0.1', release=True)), len(metadata['files']) + 1)
            with self.assertRaises(ValueError):
                module.inventory(package, version='2.0.2', release=True)
            (host/'coreclr.dll').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                module.inventory(package, version='2.0.1', release=True)

    def test_code_models_remain_but_user_model_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            source=root/'app/cloud/cloud_source/4.0.0/training_source/cloudstudio/models/network.py'
            source.parent.mkdir(parents=True)
            source.write_text('pass\n')
            self.assertEqual(len(module.inventory(root)),1)
            private=root/'models/private.cloud'
            private.parent.mkdir();private.write_bytes(b'private')
            with self.assertRaises(ValueError):module.inventory(root)

    def test_base_and_cuda_archives_have_exact_split_and_readback(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'package';root.mkdir()
            required = {
                'Community-Windows-x64': {'app/client.txt','VaporLock.exe','app/VaporLockControlCenter.exe',
                    'app/_internal/PySide6/QtSerialPort.pyd','app/_internal/PySide6/Qt6SerialPort.dll',
                    'app/VaporLockDatasetTools.exe','app/VaporLockTrainingTools.exe','engine/dml/DirectML.dll',
                    'engine/trt/VaporLockTensorRt.exe','testing-suite/VaporLock Proving Grounds.exe',
                    'app/_internal/vlui/payload/r01.js','app/_internal/cloud_dependencies.py'},
                'Annotation-CUDA-Addon': {'app/VaporLockDatasetCuda.exe'},
                'Cloud-Tools-Addon': {'app/cloud/components.json','app/cloud/inventory.json',
                    'app/cloud/VaporLockCloudTools.exe','app/cloud/assets/cloud-annotation/inventory.json',
                    'app/cloud/assets/cloud-annotation/weights.pth','runtime/cloud/common-opencv-v2/inventory.json',
                    'runtime/cloud/cpu/inventory.json','runtime/cloud/dml/inventory.json',
                    'runtime/cloud/cpu/torch/lib/torch_cpu.dll'},
                'Cloud-CUDA-Addon': {'runtime/cloud/cuda/inventory.json','runtime/cloud/cuda/provider.txt'},
            }
            for part, names in required.items():
                if part != module.COMMUNITY:
                    names.add('information/addons/'+part+'/LICENSE')
                    names.add('information/addons/'+part+'/THIRD_PARTY_NOTICES.md')
                for name in names:
                    path=root/name
                    path.parent.mkdir(parents=True,exist_ok=True)
                    path.write_bytes(('fixture '+name).encode())
            source = Path(__file__).resolve().parents[1]
            for name in module.BRIDGE_FILES:
                module.copied(source/name, root/name)
                required[module.COMMUNITY].add(name)
            host = root/'app/controller-host'
            receipt = {'schema_version':1, 'version':'2.0.8', 'driver_signing':'windows-signed', 'files':[]}
            for name in sorted(module.CONTROLLER_REQUIRED):
                path = host/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture controller')
                receipt['files'].append({'path':name, 'sha256':module.digest(path)})
                required[module.COMMUNITY].add('app/controller-host/'+name)
            (host/module.CONTROLLER_BUILD).write_text(json.dumps(receipt))
            required[module.COMMUNITY].add('app/controller-host/'+module.CONTROLLER_BUILD)
            rows = module.inventory(root, release=True)
            parts = module.release_parts(rows)
            for missing in (*module.BRIDGE_FILES, 'app/controller-host/'+module.CONTROLLER_BUILD,
                            'app/_internal/PySide6/QtSerialPort.pyd','app/_internal/PySide6/Qt6SerialPort.dll'):
                with self.assertRaisesRegex(ValueError, 'Incomplete Community'):
                    module.release_parts([r for r in rows if r['path'] != missing])
            self.assertEqual(set(parts), set(required))
            module.write_release_metadata(root,'2.0.8',parts)
            self.assertEqual(module.inventory(root, release=True), rows)
            restored = Path(folder)/'unpacked'
            seen = set()
            for part, members in parts.items():
                output=Path(folder)/(part+'.zip')
                result=module.archive(root,output,members,part=part)
                self.assertTrue(result['all_members_readback'])
                self.assertEqual(result['sha256'],hashlib.sha256(output.read_bytes()).hexdigest())
                with zipfile.ZipFile(output) as archive:
                    names = {p.removeprefix('VaporLock/') for p in archive.namelist()}
                    self.assertFalse(names & seen)
                    seen.update(names)
                    expected = required[part] | {module.CHECKSUMS[part]}
                    if part == module.COMMUNITY:
                        expected.add(module.MANIFEST)
                    self.assertEqual(names, expected)
                    self.assertEqual(result['unpacked_bytes'],sum(i.file_size for i in archive.infolist()))
                    self.assertEqual(result['largest_members'][0]['compressed_bytes'],
                                     max(i.compress_size for i in archive.infolist()))
                    checksums=archive.read('VaporLock/'+module.CHECKSUMS[part]).decode().splitlines()
                    self.assertEqual({line.split('  ')[1] for line in checksums}, required[part])
                    for line in checksums:
                        sha, name = line.split('  ')
                        self.assertEqual(hashlib.sha256(archive.read('VaporLock/'+name)).hexdigest(),sha)
                    archive.extractall(restored)
            installed = restored/'VaporLock'
            manifest = json.loads((installed/module.MANIFEST).read_bytes())
            self.assertEqual([r['path'] for r in manifest['files']], [r['path'] for r in rows])
            self.assertEqual({r['path']:r['package'] for r in manifest['files']},
                             {name:part for part,names in required.items() for name in names})
            self.assertEqual(module.inventory(installed, release=True), rows)
            with self.assertRaisesRegex(ValueError,'Duplicate Windows'):
                module.release_parts(rows+[{**rows[0],'path':rows[0]['path'].upper()}])
            with self.assertRaisesRegex(ValueError,'Incomplete Annotation-CUDA'):
                module.release_parts([row for row in rows if row['path']!='app/VaporLockDatasetCuda.exe'])
            with self.assertRaisesRegex(ValueError,'Incomplete Cloud-Tools'):
                module.release_parts([row for row in rows if row['path']!='information/addons/Cloud-Tools-Addon/LICENSE'])
            with self.assertRaisesRegex(ValueError,'mixed'):
                module.archive(root,Path(folder)/'mixed.zip',rows,part=module.COMMUNITY)
            (root/'app/VaporLockDatasetCuda.exe').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'Release input changed'):
                module.archive(root,Path(folder)/'tampered.zip',parts[module.ANNOTATION_CUDA],part=module.ANNOTATION_CUDA)

    def test_native_release_rejects_browser_runtime_even_in_nested_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundle = root/'package.zip'
            for member in ('PySide6/Qt6WebEngineCore.dll', 'QtWebEngineProcess.exe',
                           'qtwebengine_devtools_resources.debug.pak','qtwebengine_locales/en-US.pak',
                           'PySide6/QtWebChannel.pyd','icudtl.dat','v8_context_snapshot.bin','vlui_qt_host.py'):
                with zipfile.ZipFile(bundle,'w') as z:
                    z.writestr(member, b'inert')
                with self.subTest(member=member), self.assertRaisesRegex(ValueError, 'browser runtime'):
                    module.inventory(root, release=True)
            with zipfile.ZipFile(bundle, 'w') as z:
                for name in ('qwebchannel.js', 'Qt6OpenGL.dll', 'Qt6Widgets.dll','Qt6Svg.dll','qwebp.dll'):
                    z.writestr(name, b'inert')
            module.inventory(root, release=True)

    def test_release_rejects_excluded_runtime_in_nested_archives(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'component.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('PySide6/Qt6Widgets.dll', b'widget')
                bundle.writestr('PySide6/Qt6QmlModels.dll', b'qml')
                bundle.writestr('PySide6/Qt6Quick.dll', b'quick')
            self.assertEqual(module.inventory(root, release=True)[0]['path'], 'component.zip')
            for member in ('PySide6/Qt6VirtualKeyboardQml.dll', 'PySide6/Qt6Quick3DUtils.dll',
                           'PySide6/qml/QtQuick/VirtualKeyboard/qmldir',
                           'ultralytics_thop-1.0.dist-info/METADATA', 'ultralytics_platform-1.0.dist-info/LICENSE',
                           'ultralytics_annotation.py', 'hardware/Interception/mouse.sys'):
                with self.subTest(member=member):
                    with zipfile.ZipFile(archive, 'w') as bundle:
                        bundle.writestr(member, b'excluded payload')
                    with self.assertRaisesRegex(ValueError, 'Excluded .* payload in release'):
                        module.inventory(root, release=True)

    def test_optional_virtual_mouse_only_accepts_the_pinned_installer_and_notice(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            root = source/'package'
            root.mkdir()
            installer = source/'official.msi'
            installer.write_bytes(b'inert fixture')
            notice = source/'third_party/fakerinput/LICENSE'
            notice.parent.mkdir(parents=True)
            notice.write_bytes(b'upstream notice fixture')
            with patch.multiple(module, VIRTUAL_MOUSE_INSTALLER_SHA256=module.digest(installer),
                                VIRTUAL_MOUSE_NOTICE_SHA256=module.digest(notice)):
                self.assertEqual(module.inventory(root, release=True), [])
                module.stage_virtual_mouse(installer, root, source)
                self.assertEqual({row['path'] for row in module.inventory(root, release=True)},
                                 {module.VIRTUAL_MOUSE_INSTALLER, module.VIRTUAL_MOUSE_NOTICE})
                (root/module.VIRTUAL_MOUSE_NOTICE).unlink()
                with self.assertRaisesRegex(ValueError, 'exact MIT notice'):
                    module.inventory(root, release=True)
                (root/module.VIRTUAL_MOUSE_NOTICE).write_bytes(notice.read_bytes())
                (root/module.VIRTUAL_MOUSE_INSTALLER).write_bytes(b'different bytes')
                with self.assertRaisesRegex(ValueError, 'official FakerInput'):
                    module.inventory(root, release=True)
                installer.write_bytes(b'unverified')
                with self.assertRaisesRegex(ValueError, 'verified, official'):
                    module.stage_virtual_mouse(installer, root, source)

    def test_copy_native_notices_matches_runtime_binary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            native = root/'build/windows/Release'
            native.mkdir(parents=True)
            vendor = root/'build/dependencies/Microsoft.AI.DirectML.1.15.4'
            sdk_dll = vendor/'bin/x64-win/DirectML.dll'
            sdk_dll.parent.mkdir(parents=True)
            sdk_dll.write_bytes(b'native DLL from vendor')
            (vendor/'LICENSE.txt').write_bytes(b'license')
            (vendor/'ThirdPartyNotices.txt').write_bytes(b'notices')
            package = root/'build/package'
            staged = package/'engine/dml/DirectML.dll'
            staged.parent.mkdir(parents=True)
            staged.write_bytes(b'different binary')
            module.copy_native_notices(root, native, package)
            notices = package/'information/third-party/directml'
            self.assertFalse(notices.exists())
            staged.write_bytes(sdk_dll.read_bytes())
            module.copy_native_notices(root, native, package)
            self.assertEqual((notices/'LICENSE.txt').read_bytes(), b'license')
            self.assertEqual((notices/'ThirdPartyNotices.txt').read_bytes(), b'notices')

    def test_trt_acknowledgements_match_both_runtime_dlls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sdk = root/'build/dependencies/TensorRT-RTX-1.6.1.120'
            package = root/'app'
            (sdk/'doc').mkdir(parents=True)
            (sdk/'bin').mkdir()
            (package/'engine/trt').mkdir(parents=True)
            (sdk/'doc/Acknowledgements.txt').write_bytes(b'notices')
            for name in ('tensorrt_rtx_1_6.dll','tensorrt_onnxparser_rtx_1_6.dll'):
                (sdk/'bin'/name).write_bytes(b'dll')
                (package/'engine/trt'/name).write_bytes(b'dll')
            (package/'engine/trt'/name).write_bytes(b'different')
            module.copy_native_notices(root, root/'native', package)
            self.assertFalse((package/module.TRT_ACKNOWLEDGEMENTS).exists())
            (package/'engine/trt'/name).write_bytes(b'dll')
            module.copy_native_notices(root, root/'native', package)
            self.assertEqual((package/module.TRT_ACKNOWLEDGEMENTS).read_bytes(), b'notices')
            with self.assertRaisesRegex(ValueError,'Unexpected TensorRT'):
                module.copy_trt_acknowledgements(sdk/'doc/Acknowledgements.txt',package)
    def test_private_vl_artifacts_are_rejected_at_any_package_depth(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for relative, payload in (
                ('app/_internal/assets/icons/private.VL', b'model'),
                ('runtime/cloud/cuda/extra.png', module.PRIVATE_VL_MODEL_HEADER + b'model'),
                ('app/deep/tools/VL_TRAIN.exe', b'executable'),
                ('app/deep/tools/vl_private_training.lib', b'library'),
                ('information/Stage-PaidVlModel.ps1', b'private staging tool'),
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
                with self.subTest(relative=relative):
                    with self.assertRaisesRegex(ValueError, 'Private VL'):
                        module.inventory(root)
                    with self.assertRaisesRegex(ValueError, 'Excluded private-vl-artifact'):
                        module.inventory(root, release=True)
                path.unlink()

    def test_release_rejects_private_vl_names_and_bytes_in_nested_packages(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root/'component.zip'
            for member, payload, rejected in (
                ('assets/raw.vl', b'model', True),
                ('assets/renamed.png', module.PRIVATE_VL_MODEL_HEADER + b'model', True),
                ('tools/VL_Train.exe', b'inert executable', True),
                ('tools/Measure-MatchedVlYolo26s.ps1', b'inert script', True),
                ('examples/ordinary.bin', b'documentation about ' + module.PRIVATE_VL_MODEL_HEADER, False),
                ('models/independent.vldet', b'inert training asset', False),
            ):
                with self.subTest(member=member):
                    wheel = io.BytesIO()
                    with zipfile.ZipFile(wheel, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
                        bundle.writestr(member, payload)
                    with zipfile.ZipFile(path, 'w') as bundle:
                        bundle.writestr('vendor.whl', wheel.getvalue())
                    if rejected:
                        with self.assertRaisesRegex(ValueError, 'Excluded private-vl-artifact') as error:
                            module.inventory(root, release=True)
                        self.assertIn('component.zip!vendor.whl!' + member, str(error.exception))
                    else:
                        self.assertEqual(module.inventory(root, release=True)[0]['path'], path.name)

    def test_frozen_package_inspects_a_compressed_vl_prefix_without_extracting(self):
        if not importlib.util.find_spec('PyInstaller'):
            self.skipTest('PyInstaller needed to inspect a frozen candidate')
        from PyInstaller.archive.readers import CArchiveReader

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            filename = root/'app.exe'
            name = b'assets/ordinary.dat\x00'
            for prefix, rejected in ((b'normal asset', False), (module.PRIVATE_VL_MODEL_HEADER, True)):
                with self.subTest(rejected=rejected):
                    payload = prefix + b'\x00' * (256 * 1024)
                    encoded = zlib.compress(payload)
                    table = struct.pack('!IIIIBc', 18 + len(name), 0, len(encoded), len(payload), 1, b'x') + name
                    size = len(encoded) + len(table) + 88
                    footer = struct.pack('!8sIIII64s', module.PYINSTALLER_COOKIE, size, len(encoded), len(table),
                                         312, b'python312.dll')
                    filename.write_bytes(encoded + table + footer)
                    with patch.object(CArchiveReader, 'extract', side_effect=AssertionError('whole entry extracted')):
                        if rejected:
                            with self.assertRaisesRegex(ValueError, 'Excluded private-vl-artifact') as error:
                                module.inventory(root, release=True)
                            self.assertIn('app.exe!assets/ordinary.dat', str(error.exception))
                        else:
                            self.assertEqual(module.inventory(root, release=True)[0]['path'], filename.name)

    def test_copy_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'a';target=Path(folder)/'b'
            source.write_bytes(b'new');target.write_bytes(b'preserve')
            with self.assertRaises(ValueError):module.copied(source,target)
            self.assertEqual(target.read_bytes(),b'preserve')


class CommercialCandidateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.stage = self.work / 'candidate'
        self.stage.mkdir()
        self.review = self.work / 'review.json'

    def put(self, name, data=b'synthetic'):
        member = self.stage / name
        member.parent.mkdir(parents=True, exist_ok=True)
        member.write_bytes(data)
        return member

    def save(self, document):
        self.review.write_text(json.dumps(document), encoding='utf8')

    def receipt(self, categories=()):
        report = module.audit_commercial_candidate(self.stage)
        fingerprint = report['candidate_sha256']
        rights = self.work / 'synthetic-permission.txt'
        rights.write_text('Synthetic test only', encoding='utf8')
        component = {'name': 'Test fixture', 'files': report['unreviewed_files'],
                     'commercial_redistribution_reviewed': True, 'reviewed_categories': list(categories),
                     'documents': [{'file': rights.name, 'sha256': module.digest(rights)}]}
        checks = {}
        for key in module.COMMERCIAL_CHECKS:
            path = self.work / (key + '.json')
            path.write_text(json.dumps({'check': key, 'candidate_sha256': fingerprint, 'passed': True}),
                            encoding='utf8')
            checks[key] = {'file': path.name, 'sha256': module.digest(path)}
        receipt = {'schema_version': 1, 'candidate_sha256': fingerprint, 'components': [component], 'checks': checks}
        self.save(receipt)
        return receipt

    def test_unapproved_asset_changes_fingerprint_and_blocks_all_old_checks(self):
        self.put('app/reader.exe')
        self.put('information/license.txt')
        receipt = self.receipt()
        receipt['components'][0]['documents'] = [{'member': 'information/license.txt',
                                                  'sha256': module.digest(self.stage/'information/license.txt')}]
        self.save(receipt)
        self.assertTrue(module.audit_commercial_candidate(self.stage, self.review)['ready'])
        self.put('models/unreviewed.onnx')
        report = module.audit_commercial_candidate(self.stage, self.review)
        self.assertFalse(report['ready'])
        self.assertIn('models/unreviewed.onnx', report['unreviewed_files'])
        self.assertEqual(report['missing_checks'], sorted(module.COMMERCIAL_CHECKS))
        self.assertEqual(report['findings'][0]['category'], 'model-asset')

    def test_private_vl_is_prohibited_even_with_a_matching_commercial_receipt(self):
        self.put('models/customer.vl')
        self.put('assets/renamed.dat', module.PRIVATE_VL_MODEL_HEADER + b'model')
        archive = self.put('app/data.zip')
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('tools/stage-paidvlmodel.ps1', b'inert script')
        self.receipt((module.PRIVATE_VL_CATEGORY,))
        report = module.audit_commercial_candidate(self.stage, self.review)
        self.assertFalse(report['ready'])
        self.assertEqual(report['unreviewed_files'], [])
        self.assertEqual(report['missing_checks'], [])
        self.assertEqual({row['location'] for row in report['findings']},
                         {'models/customer.vl', 'assets/renamed.dat', 'app/data.zip!tools/stage-paidvlmodel.ps1'})
        self.assertTrue(any('Private VL' in problem for problem in report['issues']))

    def test_reviewed_scope_in_nested_archives_and_optional_integration(self):
        self.put('hardware/interception/LICENSE-LGPL-3.0.txt')
        self.put('hardware/README.md', b'Manually supplied from upstream')
        wheel = io.BytesIO()
        with zipfile.ZipFile(wheel, 'w') as bundle:
            bundle.writestr('ultralytics/__init__.py', b'')
            bundle.writestr('model.onnx', b'data')
        archive = self.put('app/data.zip')
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('vendor.whl', wheel.getvalue())
            bundle.writestr('plugins/Qt6VirtualKeyboard.dll', b'data')
            bundle.writestr('Interception/library/x64/interception.dll', b'data')
            bundle.writestr('tools/plain.exe', b'inert')
        receipt = self.receipt()
        report = module.audit_commercial_candidate(self.stage, self.review)
        categories = {f['category'] for f in report['findings']}
        self.assertEqual(categories, {'ultralytics', 'model-asset', 'interception', 'qt-virtual-keyboard'})
        self.assertEqual({f['member'] for f in report['findings']}, {'app/data.zip'})
        self.assertFalse(report['ready'])
        receipt['components'][0]['reviewed_categories'] = sorted(categories)
        self.save(receipt)
        reviewed = module.audit_commercial_candidate(self.stage, self.review)
        self.assertFalse(reviewed['ready'])
        self.assertTrue(any('Interception payloads' in problem for problem in reviewed['issues']))

    def test_incomplete_receipts_mismatched_hashes_and_stale_functional_check(self):
        self.put('app/client.exe')
        self.put('information/NOTICE.txt')
        receipt = self.receipt()
        component = receipt['components'][0]
        component['files'].remove('information/NOTICE.txt')
        component['required_notices'] = ['information/omitted.txt']
        component['documents'][0]['sha256'] = '0' * 64
        check = receipt['checks']['multi-model-annotation']
        test_file = self.work / check['file']
        payload = json.loads(test_file.read_bytes())
        payload['candidate_sha256'] = '1' * 64
        test_file.write_text(json.dumps(payload), encoding='utf8')
        check['sha256'] = module.digest(test_file)
        del receipt['checks']['tensorrt']
        self.save(receipt)
        report = module.audit_commercial_candidate(self.stage, self.review)
        self.assertFalse(report['ready'])
        self.assertEqual(report['unreviewed_files'], ['information/NOTICE.txt'])
        self.assertEqual(report['missing_checks'], ['multi-model-annotation','tensorrt'])
        self.assertTrue(any('redistribution evidence' in s for s in report['issues']))
        self.assertTrue(any('missing required notice' in s for s in report['issues']))

    def test_frozen_python_module_and_dll_are_inspected_without_execution(self):
        if not importlib.util.find_spec('PyInstaller'):
            self.skipTest('PyInstaller needed to inspect a frozen candidate')
        # Inert CArchive with a real PYZ name table and a dummy DLL. There is
        # no executable header, bootloader, Python code object or worker process.
        toc = marshal.dumps([('ultralytics.models', (1, 0, 0))])
        pyz = b'PYZ\x00' + importlib.util.MAGIC_NUMBER + struct.pack('!I', 12) + toc
        table = bytearray()
        for name, typ, off, size in [(b'archive.pyz', b'z', 0, len(pyz)),
                                     (b'Qt6VirtualKeyboard.dll', b'b', len(pyz), 0)]:
            table.extend(struct.pack('!IIIIBc', 19 + len(name), off, size, size, 0, typ) + name + b'\x00')
        size = len(pyz) + len(table) + 88
        footer = struct.pack('!8sIIII64s', module.PYINSTALLER_COOKIE, size, len(pyz), len(table),
                             312, b'python312.dll')
        self.put('app/reader.exe', pyz + table + footer)
        self.put('app/modules.pyz', pyz)
        report = module.audit_commercial_candidate(self.stage)
        self.assertEqual({f['category'] for f in report['findings']}, {'qt-virtual-keyboard','ultralytics'})
        self.assertEqual({f['member'] for f in report['findings']}, {'app/reader.exe','app/modules.pyz'})
        self.assertFalse(any('Could not inspect' in s for s in report['issues']))

    def test_cli_fails_closed_for_unreadable_package_or_bundled_receipt(self):
        self.put('app/broken.whl')
        self.receipt()
        cli = [sys.executable, '-B', str(SPEC.origin), '--audit-commercial', '--package', str(self.stage),
               '--evidence', str(self.review)]
        run = subprocess.run(cli, capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 1)
        self.assertTrue(any('Could not inspect app/broken.whl' in i for i in json.loads(run.stdout)['issues']))
        with self.assertRaisesRegex(ValueError, 'outside'):
            module.audit_commercial_candidate(self.stage, self.stage/'review.json')

    def test_successful_cli_only_reads_the_candidate_and_external_records(self):
        self.put('runtime/independent.vldet')
        self.receipt(('model-asset',))
        def snapshot():
            return {p.relative_to(self.work): (module.digest(p), p.stat().st_mtime_ns)
                    for p in self.work.rglob('*') if p.is_file()}
        before = snapshot()
        cli = [sys.executable, '-B', str(SPEC.origin), '--audit-commercial', '--package', str(self.stage),
               '--evidence', str(self.review)]
        run = subprocess.run(cli, capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertTrue(json.loads(run.stdout)['ready'])
        self.assertEqual(snapshot(), before)


if __name__=='__main__':unittest.main()
