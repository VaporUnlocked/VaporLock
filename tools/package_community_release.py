"""Assemble local community artifacts, without publishing or contacting services."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_public_source import _create_retained_output, _output_identity


def digest(path):
    with path.open('rb') as stream:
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


CONTROLLER_BUILD = 'CONTROLLER_BUILD.json'
CONTROLLER_REQUIRED = {
    'VaporLockControllerHost.exe', 'VaporLockControllerHost.dll',
    'VaporLockControllerHost.deps.json', 'VaporLockControllerHost.runtimeconfig.json',
    'HIDMaestro.VaporLock.Integration.dll', 'HIDMaestro.Core.dll', 'coreclr.dll', 'hostfxr.dll', 'hostpolicy.dll',
    'HIDMAESTRO-LICENSE.txt', 'HIDMAESTRO-THIRD-PARTY-NOTICES.txt',
    'HIDMAESTRO-USB-LICENSE.txt', 'HIDMAESTRO-USB-THIRD-PARTY-NOTICES.txt',
    'DOTNET-LICENSE.txt', 'DOTNET-THIRD-PARTY-NOTICES.txt',
    'profiles/vapor-lock-xbox-one-windows.json',
}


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
            if relative in ('information/RELEASE_MANIFEST.json','information/RELEASE_CHECKSUMS.sha256'):
                continue
            parts=Path(relative).parts
            if parts[0].casefold() in ('models','profiles','server_runtime','license_service','discord_key_bot'):
                raise ValueError('Private or unsupported component in release inventory')
            rows.append({'path':relative,'bytes':path.stat().st_size,'sha256':digest(path)})
    return sorted(rows,key=lambda row:row['path'])


def archive(root, output, rows, *, cuda):
    selected = [row for row in rows if row['path'].startswith('runtime/cloud/cuda/') == cuda]
    if not cuda:
        for name in ('RELEASE_MANIFEST.json','RELEASE_CHECKSUMS.sha256'):
            path=root/'information'/name
            selected.append({'path':'information/'+name,'bytes':path.stat().st_size,'sha256':digest(path)})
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
    return {'name':output.name,'bytes':output.stat().st_size,'sha256':sha,'files':len(members),'all_members_readback':True}


def standalone_proving_grounds(executable, output, version, source):
    with tempfile.TemporaryDirectory(prefix='proving-grounds-', dir=output) as staging:
        root=Path(staging)
        copied(executable,root/'VaporLock Proving Grounds.exe')
        for name in ('LICENSE','PORTABLE-README.txt','THIRD_PARTY_NOTICES.md'):
            copied(source/name,root/name)
        name='VaporLock-Proving-Grounds-'+version+'-Windows-x64.zip'
        return verified_archive(root,output/name,inventory(root),prefix='VaporLock Proving Grounds')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--native',type=Path,required=True)
    parser.add_argument('--suite',type=Path,required=True)
    parser.add_argument('--controller-host', type=Path,
                        help='Windows-signed output of build_controller_host.ps1 (default: build/controller-host if present)')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--assemble-only',action='store_true')
    parser.add_argument('--archive-only',action='store_true')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    package=plain(args.package)
    if not package.is_relative_to(root/'build'):
        raise ValueError('Assembly requires a new build package')
    version=(root/'product_version.txt').read_text().strip()
    if not args.archive_only:
        host = args.controller_host
        if host is None and (root/'build/controller-host/CONTROLLER_BUILD.json').is_file():
            host = root/'build/controller-host'
        if host is not None:
            host = plain(host)
            for name in controller_files(host, version, release=True):
                copied(host/name, package/'app/controller-host'/name)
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
        qt=package/'app/_internal'
        for directory in ('','dml','trt'):
            for name in ('vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll','msvcp140_1.dll','msvcp140_2.dll','msvcp140_codecvt_ids.dll','concrt140.dll'):
                if (qt/name).is_file():copied(qt/name,package/'engine'/directory/name)
        copied(args.suite,package/'testing-suite/VaporLock Proving Grounds.exe')
        for name in ('LICENSE','PRIVACY.md','README.md','THIRD_PARTY_NOTICES.md'):
            copied(root/name,package/'information'/name)
        for name in ('LICENSE-GPL-3.0.txt','LICENSE-LGPL-3.0.txt'):
            copied(root/'third_party/qt'/name,package/'information/third-party/qt'/name)
        copied(root/'docs/RELEASE_NOTES.md',package/'information/docs/RELEASE_NOTES.md')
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
            'For .cloud CUDA, extract the add-on into the same parent to merge the VaporLock folders.\n'
            'See information/docs/RELEASE_NOTES.md for setup, migration and GPU requirements.\n'
            'See information/LICENSE and information/THIRD_PARTY_NOTICES.md for terms.\n',
            encoding='utf-8')
    rows=inventory(package, version=version, release=True)
    metadata={'schema_version':1,'version':version,'edition':'community','unsigned':True,
              'purpose':'local file integrity and optional reproducible dependency reuse; no activation or update gate','files':rows}
    information=package/'information';information.mkdir(exist_ok=True)
    (information/'RELEASE_MANIFEST.json').write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf-8')
    (information/'RELEASE_CHECKSUMS.sha256').write_text(''.join(row['sha256']+'  '+row['path']+'\n' for row in rows),encoding='utf-8')
    if args.assemble_only:
        print(json.dumps({'assembled':True,'files':len(rows),'package':str(package)}))
        return
    output=plain(args.output);output.mkdir(parents=True,exist_ok=True)
    results=[archive(package,output/('VaporLock-'+version+'-Community-Windows-x64.zip'),rows,cuda=False),
             archive(package,output/('VaporLock-'+version+'-Cloud-CUDA-Addon.zip'),rows,cuda=True),
             standalone_proving_grounds(package/'testing-suite/VaporLock Proving Grounds.exe',
                                        output,version,root/'aim-testing-suite')]
    (output/'release-artifacts.json').write_text(json.dumps({'version':version,'assets':results},indent=2)+'\n',encoding='utf-8')
    (output/'SHA256SUMS.txt').write_text(''.join(r['sha256']+'  '+r['name']+'\n' for r in results),encoding='utf-8')
    print(json.dumps({'assets':results}))


if __name__=='__main__':main()
