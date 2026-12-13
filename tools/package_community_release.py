"""Assemble local community artifacts, without publishing or contacting services."""
from pathlib import Path
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
import zlib
sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_public_source import (ExportError, PRIVATE_VL_MODEL_HEADER, _create_retained_output,
                                  _output_identity, safe_relative)
from abcurves_assets import COMMIT as ABCURVES_COMMIT, receipt_assets


PRIVATE_VL_TOOLS = {'vl_train.exe', 'vl_bench.exe', 'vl_probe.exe', 'vl_compare_bgra.exe',
                    'vl_synthetic_scenes.exe', 'vl_private_training.lib', 'vl_private_gpu_training.lib',
                    'vl_private_dataset.lib', 'stage-paidvlmodel.ps1', 'measure-matchedvlyolo26s.ps1'}
PRIVATE_VL_CATEGORY = 'private-vl-artifact'


def private_vl_name(path):
    return path.suffix.casefold() == '.vl' or path.name.casefold() in PRIVATE_VL_TOOLS


def digest(path, *, reject_private_vl=True):
    if reject_private_vl and private_vl_name(path):
        raise ValueError('Private VL artifact in community release: ' + path.name)
    with path.open('rb') as stream:
        if reject_private_vl:
            if stream.read(len(PRIVATE_VL_MODEL_HEADER)) == PRIVATE_VL_MODEL_HEADER:
                raise ValueError('Private VL model in community release: ' + path.name)
            stream.seek(0)
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def plain(path):
    path = path.absolute()
    for node in (path, *path.parents):
        if node.exists() and (node.is_symlink() or getattr(node.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('Linked assembly path rejected')
    return path


def copied(source, target):
    plain(source)
    plain(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError('Assembly refuses an existing destination: '+target.name)
    expected = digest(source)
    with source.open('rb') as input_file, target.open('xb') as output:
        shutil.copyfileobj(input_file, output, 1024 * 1024)
    if digest(target) != expected:
        raise ValueError('Assembly copy mismatch')


VIRTUAL_MOUSE_FOLDER = 'hardware/virtual-mouse'
VIRTUAL_MOUSE_INSTALLER = VIRTUAL_MOUSE_FOLDER + '/FakerInput-0.1.1-x64.msi'
VIRTUAL_MOUSE_INSTALLER_SHA256 = '4c0aefb7340051a91d606776243298b5cd1143ef5508bbae6800c474f9ed0840'
VIRTUAL_MOUSE_NOTICE = VIRTUAL_MOUSE_FOLDER + '/LICENSE-FakerInput.txt'
VIRTUAL_MOUSE_NOTICE_SHA256 = 'cba4c35a243bcf50563f0780acd52f0a79d26d5d023505d5cdb72473f0e06066'


def verified_virtual_mouse_installer(installer):
    installer = plain(installer)
    if (installer.suffix.casefold() != '.msi' or not installer.is_file()
            or digest(installer) != VIRTUAL_MOUSE_INSTALLER_SHA256):
        raise ValueError('Use the verified, official FakerInput 0.1.1 x64 MSI.')
    return installer


def stage_virtual_mouse(installer, package, source):
    installer = verified_virtual_mouse_installer(installer)
    notice = plain(source / 'third_party/fakerinput/LICENSE')
    if not notice.is_file() or digest(notice) != VIRTUAL_MOUSE_NOTICE_SHA256:
        raise ValueError('The required FakerInput MIT notice is missing or changed.')
    copied(installer, package/VIRTUAL_MOUSE_INSTALLER)
    copied(notice, package/VIRTUAL_MOUSE_NOTICE)
    verified_virtual_mouse_installer(package/VIRTUAL_MOUSE_INSTALLER)
    if digest(package/VIRTUAL_MOUSE_NOTICE) != VIRTUAL_MOUSE_NOTICE_SHA256:
        raise ValueError('The packaged FakerInput MIT notice changed during assembly.')


def verify_virtual_mouse_receipt(rows):
    members = {row['path']: row['sha256'] for row in rows
               if row['path'].casefold().startswith(VIRTUAL_MOUSE_FOLDER + '/')}
    unexpected = members.keys() - {VIRTUAL_MOUSE_INSTALLER, VIRTUAL_MOUSE_NOTICE}
    if unexpected:
        raise ValueError('Unexpected file in the optional virtual mouse package: ' + min(unexpected))
    installer = members.get(VIRTUAL_MOUSE_INSTALLER)
    notice = members.get(VIRTUAL_MOUSE_NOTICE)
    if installer is not None or notice is not None:
        if installer != VIRTUAL_MOUSE_INSTALLER_SHA256 or notice != VIRTUAL_MOUSE_NOTICE_SHA256:
            raise ValueError('The release needs the official FakerInput MSI and its exact MIT notice.')


CONTROLLER_BUILD = 'CONTROLLER_BUILD.json'
BRIDGE_FILES = ('hardware/README.md', 'hardware/VaporLockHidBridge/VaporLockHidBridge.ino',
                'hardware/VaporLockHidBridge/BridgeProtocol.h')
TRT_ACKNOWLEDGEMENTS = 'information/third-party/tensorrt-rtx/Acknowledgements.txt'
CONTROLLER_REQUIRED = {
    'VaporLockControllerHost.exe', 'VaporLockControllerHost.dll',
    'VaporLockControllerHost.deps.json', 'VaporLockControllerHost.runtimeconfig.json',
    'HIDMaestro.VaporLock.Integration.dll', 'HIDMaestro.Core.dll', 'coreclr.dll', 'hostfxr.dll', 'hostpolicy.dll',
    'HIDMAESTRO-LICENSE.txt', 'HIDMAESTRO-THIRD-PARTY-NOTICES.txt',
    'HIDMAESTRO-USB-LICENSE.txt', 'HIDMAESTRO-USB-THIRD-PARTY-NOTICES.txt',
    'DOTNET-LICENSE.txt', 'DOTNET-THIRD-PARTY-NOTICES.txt',
    'profiles/vapor-lock-xbox-one-windows.json',
}


def controller_host(root, version, explicit=None):
    if explicit is not None:
        return plain(explicit)
    current = plain(root / 'build' / ('controller-host-' + version))
    if current.exists():
        return current
    # Support existing builders using the old output name only for this version.
    legacy = plain(root / 'build/controller-host')
    receipt = plain(legacy / CONTROLLER_BUILD)
    if receipt.is_file() and json.loads(receipt.read_bytes()).get('version') == version:
        return legacy
    raise ValueError(f'Build the {version} Xbox One host with tools/build_controller_host.ps1 or pass --controller-host.')


def controller_files(root, version, *, release=False):
    receipt = plain(root / CONTROLLER_BUILD)
    if not receipt.is_file():
        raise ValueError('Build the controller host with tools/build_controller_host.ps1 first.')
    metadata = json.loads(receipt.read_text(encoding='utf-8'))
    if metadata['schema_version'] != 1 or (version is not None and metadata['version'] != version):
        raise ValueError('Controller host build version does not match the release.')
    if release and metadata.get('driver_signing') != 'windows-signed':
        raise ValueError('Customer ZIPs require Windows-signed controller packages. Rebuild the controller host with tools/build_controller_host.ps1.')
    expected = {}
    for row in metadata['files']:
        name = row['path']
        # All extra files in the self-contained .NET publish are runtime
        # libraries, optional localized libraries and the .NET crash helper.
        if name not in CONTROLLER_REQUIRED and name != 'createdump.exe' and not re.fullmatch(
            r'(?:[a-z]{2,3}(?:-[A-Z]{2,4})?/)?[\w.-]+\.dll', name, flags=re.ASCII
        ):
            raise ValueError('Unexpected controller build member: ' + name)
        if name.casefold() in expected:
            raise ValueError('Duplicate controller build member: ' + name)
        expected[name.casefold()] = (name, row['sha256'])
    if not CONTROLLER_REQUIRED.issubset(name for name, _ in expected.values()):
        raise ValueError('The controller build is incomplete.')
    actual = set()
    for path in root.rglob('*'):
        plain(path)
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    if actual != {CONTROLLER_BUILD, *(name for name, _ in expected.values())}:
        raise ValueError('Controller build contents differ from the build receipt.')
    for name, checksum in expected.values():
        if digest(root / name) != checksum:
            raise ValueError('Controller build member failed hash verification: ' + name)
    return sorted(actual)


COMMUNITY = 'Community-Windows-x64'
ANNOTATION_CUDA = 'Annotation-CUDA-Addon'
CLOUD_TOOLS = 'Cloud-Tools-Addon'
CLOUD_CUDA = 'Cloud-CUDA-Addon'
PACKAGES = (COMMUNITY, ANNOTATION_CUDA, CLOUD_TOOLS, CLOUD_CUDA)
MANIFEST = 'information/RELEASE_MANIFEST.json'
CHECKSUMS = {part: 'information/' + ('RELEASE' if part == COMMUNITY else part) + '_CHECKSUMS.sha256'
             for part in PACKAGES}


def package_for(relative):
    """Assign every file once. Leave the authenticated Cloud inventories intact."""
    path = relative.casefold()
    if path == 'app/vaporlockdatasetcuda.exe':
        return ANNOTATION_CUDA
    if path.startswith('runtime/cloud/cuda/'):
        return CLOUD_CUDA
    if path.startswith(('app/cloud/', 'runtime/cloud/')):
        return CLOUD_TOOLS
    for addon in PACKAGES[1:]:
        if path.startswith(f'information/addons/{addon.casefold()}/'):
            return addon
    return COMMUNITY


def inventory(root, *, version=None, release=False):
    controller = root / 'app/controller-host'
    if controller.exists():
        controller_files(controller, version, release=release)
    rows = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        plain(Path(folder))
        for name in dirs:
            plain(Path(folder)/name)
        for name in files:
            path = plain(Path(folder)/name)
            relative = path.relative_to(root).as_posix()
            if relative == MANIFEST or relative in CHECKSUMS.values():
                continue
            parts=Path(relative).parts
            if parts[0].casefold() in ('models','profiles','server_runtime','license_service','discord_key_bot'):
                raise ValueError('Private or unsupported component in release inventory')
            if release and relative != VIRTUAL_MOUSE_INSTALLER:
                verify_release_runtime_member(path, relative)
            rows.append({'path':relative,'bytes':path.stat().st_size,'sha256':digest(path)})
    if release:
        verify_virtual_mouse_receipt(rows)
        if (root/'app/VaporLockMotionTools.exe').exists():
            verify_motion_package(root)
    return sorted(rows,key=lambda row:row['path'])


def verify_motion_package(root):
    """The optional helper must retain the build identity and upstream notices."""
    helper=plain(root/'app/VaporLockMotionTools.exe')
    receipt=json.loads(plain(root/'app/MOTION_BUILD.json').read_bytes())
    upstream=plain(root/'information/third-party/abcurves/UPSTREAM.json').read_bytes()
    expected=receipt_assets(upstream)
    if receipt.get('schema_version')!=1 or receipt.get('upstream_commit')!=ABCURVES_COMMIT:
        raise ValueError('ABCurves build provenance differs')
    if receipt.get('assets')!=expected or receipt.get('executable')!={'bytes':helper.stat().st_size,'sha256':digest(helper)}:
        raise ValueError('ABCurves helper build identity differs')
    for name in ('LICENSE','DATASET_LICENSE.md'):
        path=plain(root/'information/third-party/abcurves'/name)
        if {'bytes':path.stat().st_size,'sha256':digest(path)}!=expected[name]:
            raise ValueError('ABCurves upstream notice differs')
    for name in ('numpy/LICENSE.txt','onnxruntime/LICENSE','onnxruntime/ThirdPartyNotices.txt'):
        path=plain(root/'information/third-party/motion-licenses'/name)
        if not path.is_file() or not path.stat().st_size:
            raise ValueError('Missing motion helper runtime notice')


def release_parts(rows):
    parts = {part: [] for part in PACKAGES}
    seen = set()
    for row in rows:
        name = row['path']
        if name.casefold() in seen:
            raise ValueError('Duplicate Windows release path: ' + name)
        seen.add(name.casefold())
        parts[package_for(name)].append(row)
    required = {
        COMMUNITY: ('VaporLock.exe', 'app/VaporLockControlCenter.exe', 'app/VaporLockDatasetTools.exe',
                    'app/VaporLockTrainingTools.exe', 'engine/dml/DirectML.dll',
                    'app/controller-host/' + CONTROLLER_BUILD, 'app/controller-host/VaporLockControllerHost.exe',
                    'app/_internal/PySide6/QtSerialPort.pyd', 'app/_internal/PySide6/Qt6SerialPort.dll',
                    *BRIDGE_FILES),
        ANNOTATION_CUDA: ('app/VaporLockDatasetCuda.exe',),
        CLOUD_TOOLS: ('app/cloud/VaporLockCloudTools.exe', 'app/cloud/components.json',
                      'app/cloud/inventory.json', 'app/cloud/assets/cloud-annotation/inventory.json',
                      'runtime/cloud/common-opencv-v2/inventory.json', 'runtime/cloud/cpu/inventory.json',
                      'runtime/cloud/dml/inventory.json'),
        CLOUD_CUDA: ('runtime/cloud/cuda/inventory.json',),
    }
    for part, names in required.items():
        missing = set(names) - {row['path'] for row in parts[part] if row['bytes'] > 0}
        if part != COMMUNITY:
            notices = {f'information/addons/{part}/{name}' for name in ('LICENSE','THIRD_PARTY_NOTICES.md')}
            missing.update(notices - {row['path'] for row in parts[part] if row['bytes'] > 0})
        if missing:
            raise ValueError(f'Incomplete {part} package: {sorted(missing)}')
    return parts


def write_release_metadata(root, version, parts):
    # Keep one complete manifest for authenticated dependency reuse and native
    # repair. Checksums are scoped to installed packages, including add-ons.
    (root/'information').mkdir(parents=True,exist_ok=True)
    metadata = {'schema_version':1, 'version':version, 'edition':'community', 'unsigned':True,
                'purpose':'local file integrity and optional reproducible dependency reuse; no activation or update gate',
                'files':sorted(({**row, 'package':part} for part, rows in parts.items() for row in rows),
                               key=lambda row: row['path'])}
    (root/MANIFEST).write_text(json.dumps(metadata, separators=(',', ':'))+'\n', encoding='utf-8')
    for part, rows in parts.items():
        (root/CHECKSUMS[part]).write_text(''.join(row['sha256']+'  '+row['path']+'\n' for row in rows),
                                         encoding='utf-8')


def archive(root, output, rows, *, part):
    selected = list(rows)
    if not selected or any(package_for(row['path']) != part for row in selected):
        raise ValueError('Empty or mixed release package: ' + part)
    names = [CHECKSUMS[part]]
    if part == COMMUNITY:
        names.append(MANIFEST)
    for name in names:
        path=plain(root/name)
        selected.append({'path':name,'bytes':path.stat().st_size,'sha256':digest(path)})
    return verified_archive(root, output, selected, prefix='VaporLock')


def verified_archive(root, output, members, *, prefix):
    if output.exists():
        raise ValueError('Refusing existing release archive')
    with _create_retained_output(output) as file:
        with zipfile.ZipFile(file,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as package:
            for row in members:
                path=root/row['path']
                if digest(path)!=row['sha256']:
                    raise ValueError('Release input changed')
                package.write(path,prefix+'/'+row['path'])
        file.flush()
        os.fsync(file.fileno())
        frozen=_output_identity(output,file,links=1)
        file.seek(0)
        with zipfile.ZipFile(file) as package:
            if len(package.infolist())!=len(members):raise ValueError('Release member count mismatch')
            unpacked = sum(info.file_size for info in package.infolist())
            largest = [{'path':info.filename, 'compressed_bytes':info.compress_size}
                       for info in sorted(package.infolist(), key=lambda item: item.compress_size, reverse=True)[:10]]
            for row in members:
                checksum=hashlib.sha256();total=0
                with package.open(prefix+'/'+row['path']) as member:
                    for chunk in iter(lambda:member.read(1024*1024),b''):
                        checksum.update(chunk);total+=len(chunk)
                if total!=row['bytes'] or checksum.hexdigest()!=row['sha256']:
                    raise ValueError('Release archive member readback mismatch')
        file.seek(0)
        sha=hashlib.file_digest(file,'sha256').hexdigest()
        _output_identity(output,file,links=1,frozen=frozen)
    if output.stat().st_size>=2*1024**3:
        raise ValueError('Release asset exceeds GitHub per-file limit')
    return {'name':output.name,'bytes':output.stat().st_size,'sha256':sha,'files':len(members),
            'unpacked_bytes':unpacked,'largest_members':largest,'all_members_readback':True}


def standalone_proving_grounds(executable, output, version, source):
    with tempfile.TemporaryDirectory(prefix='proving-grounds-', dir=output) as staging:
        root=Path(staging)
        copied(executable,root/'VaporLock Proving Grounds.exe')
        for name in ('LICENSE','PORTABLE-README.txt','THIRD_PARTY_NOTICES.md','BUNDLED_LICENSES.txt'):
            copied(source/name,root/name)
        name='VaporLock-Proving-Grounds-'+version+'-Windows-x64.zip'
        return verified_archive(root,output/name,inventory(root),prefix='VaporLock Proving Grounds')


COMMERCIAL_CHECKS = ('independent-training', 'multi-model-annotation', 'tensorrt')
PACKAGE_ARCHIVES = {'.zip', '.whl', '.egg', '.nupkg', '.jar'}
MODEL_ASSETS = {'.pt', '.pth', '.ckpt', '.safetensors', '.onnx', '.engine', '.plan', '.cloud', '.vldet', '.tflite'}
PYINSTALLER_COOKIE = b'MEI\x0c\x0b\x0a\x0b\x0e'


def has_frozen_cookie(stream):
    overlap = b''
    for block in iter(lambda: stream.read(2**20), b''):
        if PYINSTALLER_COOKIE in overlap + block:
            return True
        overlap = block[-len(PYINSTALLER_COOKIE):]
    return False


# Qt's GPL-only product modules are optional to the desktop GUI. The ordinary
# Qt Core, Widgets, QML, Quick and WebEngine libraries have their own terms.
RESTRICTED_QT_MODULES = (
    'canvaspainter', 'coap', 'graphs', 'grpc', 'httpserver', 'lottieanimation',
    'mqtt', 'networkauth', 'qmlcompiler', 'quick3d', 'quicktimeline', 'waylandcompositor',
)
RETIRED_HOSTED_MODULES = {'ultralytics_annotation', 'ultralytics_credentials'}


def excluded_qt_module(name):
    path = Path(name.replace('\\', '/').casefold())
    if (any(p.startswith(('qtvirtualkeyboard', 'qt6virtualkeyboard')) for p in path.parts)
            or any(a == 'qtquick' and b == 'virtualkeyboard' for a, b in zip(path.parts, path.parts[1:]))):
        return 'qt-virtual-keyboard'
    module_prefixes = tuple(prefix + module for module in RESTRICTED_QT_MODULES
                            for prefix in ('qt', 'qt6'))
    if any(p.startswith(module_prefixes) for p in path.parts):
        return 'qt-restricted-module'
    return None


def excluded_runtime_category(name):
    path = Path(name.replace('\\', '/').casefold())
    if private_vl_name(path):
        return PRIVATE_VL_CATEGORY
    qt = excluded_qt_module(name)
    if qt:
        return qt
    if any(p == 'ultralytics' or Path(p).stem in RETIRED_HOSTED_MODULES
           or (p.startswith(('ultralytics-', 'ultralytics_')) and p.endswith(('.dist-info', '.whl', '.egg-info')))
           for p in path.parts):
        return 'ultralytics'
    driver_files = {'.dll', '.exe', '.msi', '.sys', '.inf', '.cat', '.zip'}
    if ('interception' in path.stem and path.suffix in driver_files) or (
            'interception' in path.parts and path.suffix in driver_files):
        return 'interception'
    if 'fakerinput' in path.stem and path.suffix in driver_files:
        # A single pinned staged MSI is admitted by the release inventory.
        return 'virtual-mouse-driver'
    return None


def bundled_category(name):
    return excluded_runtime_category(name) or (
        'model-asset' if Path(name.replace('\\', '/')).suffix.casefold() in MODEL_ASSETS else None)


def scan_zip_names(source, visit, location, depth=0):
    # Inspect only the model signature prefix unless the member is itself a
    # supported container or executable. No member is written or executed.
    if depth > 4:
        raise ValueError('Nested archive inspection depth exceeded')
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            member = str(safe_relative(info.filename.replace('\\', '/')))
            inner = location + '!' + member
            with archive.open(info) as stream:
                if stream.read(len(PRIVATE_VL_MODEL_HEADER)) == PRIVATE_VL_MODEL_HEADER:
                    visit(member, inner, PRIVATE_VL_CATEGORY)
                    continue
                visit(member, inner)
                suffix = Path(member).suffix.casefold()
                if suffix in PACKAGE_ARCHIVES:
                    stream.seek(0)
                    scan_zip_names(stream, visit, inner, depth + 1)
                elif suffix == '.exe':
                    stream.seek(0)
                    if has_frozen_cookie(stream):
                        raise ValueError('Audit nested frozen executables in an unpacked staging tree')


def frozen_member_has_vl_header(source, archive, entry):
    offset, size, _, compressed, _ = entry
    # CArchiveReader.extract inflates the entire entry. Use its recorded
    # offset with an output limit so a large library only costs a prefix read.
    source.seek(archive._start_offset + offset)
    prefix_size = len(PRIVATE_VL_MODEL_HEADER)
    if not compressed:
        return source.read(min(size, prefix_size)) == PRIVATE_VL_MODEL_HEADER
    decoder = zlib.decompressobj()
    encoded = source.read(min(size, 64 * 1024))
    prefix = decoder.decompress(encoded, prefix_size)
    if len(prefix) < prefix_size and len(encoded) < size:
        raise ValueError('Frozen archive member prefix exceeds inspection limit')
    return prefix == PRIVATE_VL_MODEL_HEADER


def scan_staged_member(path, relative, visit):
    with path.open('rb') as source:
        if source.read(len(PRIVATE_VL_MODEL_HEADER)) == PRIVATE_VL_MODEL_HEADER:
            visit(relative, relative, PRIVATE_VL_CATEGORY)
            return
    visit(relative, relative)
    suffix = path.suffix.casefold()
    if suffix in PACKAGE_ARCHIVES or (suffix == '.pyz' and zipfile.is_zipfile(path)):
        scan_zip_names(path, visit, relative)
    elif suffix == '.pyz':
        from PyInstaller.loader.pyimod01_archive import ZlibArchiveReader
        for module in ZlibArchiveReader(str(path)).toc:
            visit(module.replace('.', '/'), relative + '!' + module)
    elif suffix in {'.exe', '.pkg'}:
        with path.open('rb') as source:
            if not has_frozen_cookie(source):
                return
        # PyInstaller is already a release-build dependency. A missing reader
        # must block the audit instead of silently skipping a bundled program.
        from PyInstaller.archive.readers import CArchiveReader
        archive = CArchiveReader(str(path))
        with path.open('rb') as source:
            for member, entry in archive.toc.items():
                name = member.replace('\\', '/')
                location = relative + '!' + name
                if frozen_member_has_vl_header(source, archive, entry):
                    visit(name, location, PRIVATE_VL_CATEGORY)
                    continue
                visit(name, location)
                if entry[-1] == 'z':
                    for module in archive.open_embedded_archive(member).toc:
                        visit(module.replace('.', '/'), location + '!' + module)
                elif Path(name).suffix.casefold() in PACKAGE_ARCHIVES:
                    if entry[2] > 128 * 1024**2:
                        raise ValueError('Frozen nested archive too large for in-memory inspection')
                    scan_zip_names(io.BytesIO(archive.extract(member)), visit, location)
                elif Path(name).suffix.casefold() == '.exe':
                    if entry[2] > 128 * 1024**2:
                        raise ValueError('Frozen nested executable too large for in-memory inspection')
                    if has_frozen_cookie(io.BytesIO(archive.extract(member))):
                        raise ValueError('Audit nested frozen executables in an unpacked staging tree')


def browser_runtime(member):
    """The native app still verifies fixed UI resources, including qwebchannel.js."""
    path = Path(member.replace('\\', '/').casefold())
    return (path.name.startswith(('qt6webengine','qtwebengine','qt6webchannel','qtwebchannel',
                                  'v8_context_snapshot'))
            or path.name == 'icudtl.dat' or 'qtwebengine_locales' in path.parts
            or path.stem == 'vlui_qt_host')


def verify_release_runtime_member(path, relative):
    def reject(member, location, detected=None):
        category = detected or excluded_runtime_category(member)
        if category:
            raise ValueError(f'Excluded {category} payload in release: {location}')
        if browser_runtime(member):
            raise ValueError(f'Unexpected browser runtime in native release: {location}')

    scan_staged_member(path, relative, reject)


def commercial_evidence(evidence, root, fingerprint, members, findings):
    """Validate explicit human review and external records against this exact tree."""
    if plain(evidence).is_relative_to(root):
        raise ValueError('Supply the review receipt outside the candidate')
    receipt = json.loads(evidence.read_bytes())
    if receipt.get('schema_version') != 1 or receipt.get('candidate_sha256') != fingerprint:
        return set(), ['Receipt schema or candidate fingerprint does not match'], [], []

    def external_file(record):
        reference = plain(evidence.parent / safe_relative(record['file']))
        if reference.is_relative_to(root):
            raise ValueError('Private review documents must be outside the candidate')
        return reference

    def document(record):
        if not isinstance(record, dict) or not re.fullmatch('[a-f0-9]{64}', str(record.get('sha256', ''))):
            raise ValueError('Review document requires a SHA-256 digest')
        if 'member' in record:
            return members.get(str(safe_relative(record['member']))) == record['sha256']
        reference = external_file(record)
        return reference.is_file() and digest(reference) == record['sha256']

    checked_paths = set()
    missing = []
    decisions = []
    for component in receipt['components']:
        name = component['name']
        if not isinstance(name, str) or not name.strip():
            raise ValueError('Each reviewed component needs a name')
        files = component['files']
        if not isinstance(files, list) or not files:
            raise ValueError('Each reviewed component needs exact member paths')
        paths = {str(safe_relative(member)) for member in files}
        if len(paths) != len(files) or paths - members.keys() or checked_paths & paths:
            raise ValueError('Component paths must exist and belong to exactly one review')
        evidence_docs = component.get('documents')
        if not isinstance(evidence_docs, list) or not evidence_docs or not all(document(r) for r in evidence_docs):
            missing.append(name + ': missing or changed redistribution evidence')
        if component.get('commercial_redistribution_reviewed') is not True:
            missing.append(name + ': no commercial redistribution decision')
        categories = {finding['category'] for finding in findings if finding['member'] in paths}
        reviewed = component.get('reviewed_categories', [])
        if not isinstance(reviewed, list) or not all(isinstance(c, str) for c in reviewed):
            raise ValueError('Reviewed categories must be a list of names')
        for category in sorted(categories - set(reviewed)):
            missing.append(name + ': unreviewed bundled ' + category)
        for notice in component.get('required_notices', []):
            if str(safe_relative(notice)) not in members:
                missing.append(name + ': missing required notice ' + notice)
        checked_paths.update(paths)
        decisions.append({'component': name, 'files': len(paths), 'categories': sorted(categories)})

    checks = []
    for key in COMMERCIAL_CHECKS:
        ref = receipt.get('checks', {}).get(key)
        if not ref:
            continue
        path = external_file(ref)
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref.get('sha256'):
            continue
        check = json.loads(raw)
        if (check.get('check') == key and check.get('candidate_sha256') == fingerprint and
                check.get('passed') is True):
            checks.append(key)
    return checked_paths, missing, decisions, checks


def audit_commercial_candidate(package, evidence=None):
    """Read-only staged-file audit. No upload, installer, or candidate code execution."""
    root = plain(package)
    if not root.is_dir():
        raise ValueError('Supply an existing candidate directory')
    if evidence is not None and plain(evidence).is_relative_to(root):
        raise ValueError('Supply the review receipt outside the candidate')
    members, findings, issues = {}, [], []
    paths_seen = set()

    def fail_walk(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail_walk):
        for child in dirs:
            plain(Path(directory) / child)
        for child in files:
            path = plain(Path(directory) / child)
            relative = path.relative_to(root).as_posix()
            safe_relative(relative)
            if relative.casefold() in paths_seen:
                raise ValueError('Duplicate Windows candidate path')
            paths_seen.add(relative.casefold())
            if not path.is_file():
                raise ValueError('Only regular staged files may be audited')
            before = path.stat()
            # Audit everything for a complete fingerprint and report any
            # prohibited bytes through the same scanner used for assembly.
            members[relative] = digest(path, reject_private_vl=False)

            def visit(member, location, detected=None):
                category = detected or bundled_category(member)
                if category:
                    findings.append({'category': category, 'member': relative, 'location': location})
            try:
                scan_staged_member(path, relative, visit)
            except ModuleNotFoundError:
                issues.append('Could not inspect ' + relative + ' (PyInstaller archive reader unavailable)')
            except Exception as err:
                issues.append('Could not inspect ' + relative + ' (' + type(err).__name__ + ')')
            after = path.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                raise ValueError('A candidate member changed during inspection')
    fingerprint = hashlib.sha256(json.dumps(members, sort_keys=True, ensure_ascii=False,
                                            separators=(',', ':')).encode('utf-8')).hexdigest()
    checked, decisions, checks = set(), [], []
    if not members:
        issues.append('Candidate is empty')
    try:
        verify_virtual_mouse_receipt({'path': name, 'sha256': value} for name, value in members.items())
        if any(row['category'] == 'virtual-mouse-driver' and (
            row['member'] != VIRTUAL_MOUSE_INSTALLER or row['location'] != VIRTUAL_MOUSE_INSTALLER
        ) for row in findings):
            raise ValueError('Unexpected FakerInput payload in the release.')
    except ValueError as err:
        issues.append(str(err))
    if any(row['category'] == 'interception' for row in findings):
        issues.append('Interception payloads are excluded from VaporLock releases.')
    if any(row['category'] == PRIVATE_VL_CATEGORY for row in findings):
        issues.append('Private VL models and tooling are excluded from community releases.')
    if evidence is None:
        issues.append('No commercial review receipt supplied')
    else:
        try:
            checked, missing, decisions, checks = commercial_evidence(plain(evidence), root, fingerprint, members, findings)
            issues.extend(missing)
        except (ValueError, ExportError) as err:
            issues.append('Invalid commercial review receipt: ' + str(err))
        except (OSError, KeyError, TypeError, AttributeError) as err:
            issues.append('Invalid commercial review receipt (' + type(err).__name__ + ')')
    unreviewed = sorted(members.keys() - checked)
    missing_checks = sorted(set(COMMERCIAL_CHECKS) - set(checks))
    return {'candidate_sha256': fingerprint, 'files': len(members), 'unreviewed_files': unreviewed,
            'findings': sorted(findings, key=lambda f: (f['location'], f['category'])),
            'issues': issues, 'components': decisions, 'missing_checks': missing_checks,
            'ready': bool(members) and not (issues or unreviewed or missing_checks)}


def commercial_audit_cli():
    parser = argparse.ArgumentParser(description='Read-only commercial candidate audit. No assets are created.',
        epilog='First run without evidence to obtain the fingerprint and exact paths. An external JSON receipt '
               'uses schema_version 1, candidate_sha256, components and checks. Each component has a name, files '
               '(exact paths), commercial_redistribution_reviewed (true), documents, reviewed_categories and '
               'required_notices. Each document uses file (relative to receipt) or member (staged public notice), '
               'and sha256. For each required check, supply an external file and sha256. Its JSON contains check, '
               'passed (true) and the same candidate_sha256. The audit verifies records and hashes; determining '
               'whether rights cover the intended distribution is the reviewer\'s responsibility.')
    parser.add_argument('--audit-commercial', action='store_true', required=True)
    parser.add_argument('--package', type=Path, required=True, help='unpacked release candidate')
    parser.add_argument('--evidence', type=Path, help='private external review receipt for these exact files')
    args = parser.parse_args()
    try:
        result = audit_commercial_candidate(args.package, args.evidence)
    except (OSError, ValueError, ExportError) as err:
        result = {'ready': False, 'issues': ['Could not audit candidate (' + type(err).__name__ + ')']}
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result['ready'] else 1


def copy_trt_acknowledgements(archive_path, package):
    """Match both runtime DLLs before taking the original notice from the pinned SDK ZIP."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'ui'))
    try:
        from acceleration_install import TENSORRT_RTX_RUNTIME_FILES, TENSORRT_RTX_SDK_DIRECTORY, TENSORRT_RTX_SHA256
    finally:
        sys.path.pop(0)
    archive_path = plain(archive_path)
    if digest(archive_path) != TENSORRT_RTX_SHA256:
        raise ValueError('Unexpected TensorRT RTX developer archive.')
    with zipfile.ZipFile(archive_path) as archive:
        for filename in TENSORRT_RTX_RUNTIME_FILES:
            with archive.open(f'{TENSORRT_RTX_SDK_DIRECTORY}/bin/{filename}') as stream:
                expected = hashlib.file_digest(stream,'sha256').hexdigest()
            if digest(plain(package/'engine/trt'/filename)) != expected:
                raise ValueError('TensorRT RTX archive differs from the packaged runtime.')
        notice = archive.read(TENSORRT_RTX_SDK_DIRECTORY+'/doc/Acknowledgements.txt')
    target = plain(package/TRT_ACKNOWLEDGEMENTS)
    target.parent.mkdir(exist_ok=True, parents=True)
    with target.open('xb') as stream:
        stream.write(notice)


def copy_native_notices(root, native, package):
    """Copy upstream notices only when they match the staged native runtime."""
    cache = native.parent / 'CMakeCache.txt'
    settings = {}
    known_roots = {'ONNXRUNTIME_ROOT', 'ONNXRUNTIME_DML_ROOT', 'VAPORLOCK_DIRECTML_ROOT',
                   'VAPORLOCK_TENSORRT_RTX_ROOT'}
    if cache.is_file():
        for line in cache.read_text(encoding='utf-8').splitlines():
            key, sep, value = line.partition(':PATH=')
            if sep and key in known_roots and value and not value.endswith('-NOTFOUND'):
                settings[key] = Path(value)
    dependencies = root / 'build/dependencies'
    specs = (
        ('onnxruntime', 'engine/onnxruntime.dll', 'runtimes/win-x64/native/onnxruntime.dll',
         'ONNXRUNTIME_ROOT', 'Microsoft.ML.OnnxRuntime.Gpu.Windows.1.29.0'),
        ('onnxruntime-directml', 'engine/dml/onnxruntime.dll', 'runtimes/win-x64/native/onnxruntime.dll',
         'ONNXRUNTIME_DML_ROOT', 'Microsoft.ML.OnnxRuntime.DirectML.1.24.4'),
        ('directml', 'engine/dml/DirectML.dll', 'bin/x64-win/DirectML.dll',
         'VAPORLOCK_DIRECTML_ROOT', 'Microsoft.AI.DirectML.1.15.4'),
        ('tensorrt-rtx', 'engine/trt/tensorrt_rtx_1_6.dll', 'bin/tensorrt_rtx_1_6.dll',
         'VAPORLOCK_TENSORRT_RTX_ROOT', 'TensorRT-RTX-1.6.1.120'),
    )
    notice_names = ('LICENSE', 'LICENSE.txt', 'LICENSE-CODE.txt', 'NOTICE', 'NOTICE.txt', 'ThirdPartyNotices.txt')
    for component, staged_name, sdk_name, setting, default in specs:
        staged = package / staged_name
        candidates = dict.fromkeys((settings.get(setting, dependencies/default), dependencies/default))
        for sdk in candidates:
            notices = [sdk / name for name in notice_names if (sdk / name).is_file()]
            matching = sdk / sdk_name
            if not notices or not matching.is_file() or digest(matching) != digest(staged):
                continue
            for notice in notices:
                copied(notice, package/'information/third-party'/component/notice.name)
            break
    # NVIDIA places its third-party acknowledgements in doc/, outside the SDK root notices.
    sdk = settings.get('VAPORLOCK_TENSORRT_RTX_ROOT', dependencies/'TensorRT-RTX-1.6.1.120')
    acknowledgements = sdk/'doc/Acknowledgements.txt'
    if acknowledgements.is_file() and all(
        (sdk/'bin'/name).is_file() and (package/'engine/trt'/name).is_file()
        and digest(sdk/'bin'/name) == digest(package/'engine/trt'/name)
        for name in ('tensorrt_rtx_1_6.dll','tensorrt_onnxparser_rtx_1_6.dll')
    ):
        copied(acknowledgements, package/TRT_ACKNOWLEDGEMENTS)


def main():
    parser=argparse.ArgumentParser(description=__doc__, epilog='For a read-only candidate audit use --audit-commercial --help.')
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--native',type=Path,required=True)
    parser.add_argument('--suite',type=Path,required=True)
    parser.add_argument('--controller-host', type=Path,
                        help='Verified output of build_controller_host.ps1 (default: build/controller-host-<version>)')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--virtual-mouse-msi', type=Path, help='Explicitly include the official FakerInput 0.1.1 x64 installer')
    parser.add_argument('--tensorrt-archive', type=Path, help='Original NVIDIA SDK ZIP for acknowledgements when the locally staged SDK contains only binaries and headers')
    parser.add_argument('--assemble-only',action='store_true')
    parser.add_argument('--archive-only',action='store_true')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    package=plain(args.package)
    if not package.is_relative_to(root/'build'):
        raise ValueError('Assembly requires a new build package')
    version=(root/'product_version.txt').read_text().strip()
    if args.virtual_mouse_msi is not None:
        if args.archive_only:
            parser.error('--virtual-mouse-msi is available during assembly only')
        verified_virtual_mouse_installer(args.virtual_mouse_msi)
    if not args.archive_only:
        verify_motion_package(package)
        host = controller_host(root, version, args.controller_host)
        for name in controller_files(host, version, release=True):
            copied(host/name, package/'app/controller-host'/name)
        for name in BRIDGE_FILES:
            copied(root/name, package/name)
        copied(args.native/'VaporLockLauncher.exe',package/'VaporLock.exe')
        for directory, names in (
            ('',('VaporLock.exe','VaporLockMouseHost.exe','onnxruntime.dll','onnxruntime_providers_shared.dll')),
            ('dml',('VaporLockDml.exe','onnxruntime.dll','onnxruntime_providers_shared.dll')),
            ('trt',('VaporLockTensorRt.exe','onnxruntime.dll','onnxruntime_providers_shared.dll','tensorrt_rtx_1_6.dll','tensorrt_onnxparser_rtx_1_6.dll'))):
            for name in names:
                copied(args.native/directory/name,package/'engine'/directory/name)
        native_directml = args.native/'dml/DirectML.dll'
        if not native_directml.is_file():
            # Older native builds staged the redistributable in the Cloud cohort.
            native_directml = package/'runtime/cloud/dml/onnxruntime/capi/DirectML.dll'
        copied(native_directml,package/'engine/dml/DirectML.dll')
        copy_native_notices(root, args.native, package)
        if args.tensorrt_archive is not None and not (package/TRT_ACKNOWLEDGEMENTS).exists():
            copy_trt_acknowledgements(args.tensorrt_archive, package)
        qt=package/'app/_internal'
        for directory in ('','dml','trt'):
            for name in ('vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll','msvcp140_1.dll','msvcp140_2.dll','msvcp140_codecvt_ids.dll','concrt140.dll'):
                if (qt/name).is_file():copied(qt/name,package/'engine'/directory/name)
        if args.virtual_mouse_msi is not None:
            stage_virtual_mouse(args.virtual_mouse_msi, package, root)
        copied(args.suite,package/'testing-suite/VaporLock Proving Grounds.exe')
        copied(root/'aim-testing-suite/BUNDLED_LICENSES.txt',package/'testing-suite/BUNDLED_LICENSES.txt')
        for name in ('LICENSE','PRIVACY.md','README.md','THIRD_PARTY_NOTICES.md'):
            copied(root/name,package/'information'/name)
        for part in PACKAGES[1:]:
            for name in ('LICENSE','THIRD_PARTY_NOTICES.md'):
                copied(root/name,package/'information/addons'/part/name)
        for name in ('LICENSE-GPL-3.0.txt','LICENSE-LGPL-3.0.txt'):
            copied(root/'third_party/qt'/name,package/'information/third-party/qt'/name)
        for name in ('RELEASE_NOTES.md', 'BUILDING.md'):
            copied(root/'docs'/name, package/'information/docs'/name)
        for directory, dirs, files in os.walk(root/'guides',followlinks=False):
            plain(Path(directory))
            for name in dirs:plain(Path(directory)/name)
            for name in files:
                path=plain(Path(directory)/name)
                if path.suffix.casefold() in ('.html','.css','.png','.svg'):
                    copied(path,package/'guides'/path.relative_to(root/'guides'))
        copied(root/'VaporLock-Settings-Guide.html',package/'VaporLock-Settings-Guide.html')
        (package/'README.txt').write_text(
            'VaporLock '+version+' Community\n\n'
            'Extract into a fresh folder and run VaporLock.exe. No account or key is required.\n'
            'Open Proving Grounds in VaporLock to play Industrial Yard or the Firing Range.\n'
            'For detection, import a compatible model from Model Library or add it to models.\n'
            'CPU and DirectML annotation are included. For CUDA annotation use Annotation-CUDA-Addon.\n'
            'For Pico 2, Arduino or Teensy setup and the no-movement bridge check, see hardware/README.md.\n'
            'For .cloud Studio, SAM and .cloud models use Cloud-Tools-Addon. For .cloud CUDA also add Cloud-CUDA-Addon.\n'
            'Close VaporLock and extract matching '+version+' add-ons into the same parent so the VaporLock folders merge.\n'
            'The manifest lists every package. Each ZIP has its own checksum list under information.\n'
            'See information/docs/RELEASE_NOTES.md for setup, migration and GPU requirements.\n'
            'See information/LICENSE and information/THIRD_PARTY_NOTICES.md for terms.\n',
            encoding='utf-8')
    if not (package/TRT_ACKNOWLEDGEMENTS).is_file() or not (package/TRT_ACKNOWLEDGEMENTS).stat().st_size:
        raise ValueError('Missing TensorRT RTX acknowledgements. Supply --tensorrt-archive with the matching NVIDIA SDK ZIP during assembly.')
    rows=inventory(package, version=version, release=True)
    parts=release_parts(rows)
    write_release_metadata(package,version,parts)
    if args.assemble_only:
        print(json.dumps({'assembled':True,'files':len(rows),'package':str(package)}))
        return
    output=plain(args.output);output.mkdir(parents=True,exist_ok=True)
    results=[archive(package,output/f'VaporLock-{version}-{part}.zip',members,part=part)
             for part,members in parts.items()]
    results.append(standalone_proving_grounds(package/'testing-suite/VaporLock Proving Grounds.exe',
                                              output,version,root/'aim-testing-suite'))
    (output/'release-artifacts.json').write_text(json.dumps({'version':version,'assets':results},indent=2)+'\n',encoding='utf-8')
    (output/'SHA256SUMS.txt').write_text(''.join(r['sha256']+'  '+r['name']+'\n' for r in results),encoding='utf-8')
    print(json.dumps({'assets':results}))


if __name__=='__main__':
    if '--audit-commercial' in sys.argv[1:]:
        raise SystemExit(commercial_audit_cli())
    main()
