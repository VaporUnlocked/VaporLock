"""Freeze one unrestricted portable client from the checkout and its build environments."""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import argparse, ast, ctypes, hashlib, json, os, re, shutil, struct, subprocess, sys, time, uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package_community_release import excluded_qt_module, excluded_runtime_category, verify_release_runtime_member
from abcurves_assets import COMMIT as ABCURVES_COMMIT, verified_assets

ROOT=Path(__file__).resolve().parents[1]
RETIRED=frozenset(('licensing','license_monitor','license_recovery','offline_lease','worker_entitlement',
    'start_policy','update_notifier','statistics_reporter','official_models','release_client','catalog_state',
    'release_archive','installer_terms'))
GUI_HIDDEN=('tuning_tools','motion_compensation','local_control_api','cryptography.hazmat.backends.openssl')
GUI_EXCLUDE=('vlui_qt_host','PySide6.QtWebEngineCore','PySide6.QtWebEngineWidgets',
             'PySide6.QtWebEngineQuick','PySide6.QtWebChannel','PySide6.QtQml',
             'PySide6.QtQuick','PySide6.QtQuickWidgets','PySide6.QtQuickControls2','PySide6.QtQuick3D')
VC_NAMES=('vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll','msvcp140_1.dll','msvcp140_2.dll',
          'msvcp140_codecvt_ids.dll','concrt140.dll')

def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def plain(path):
    path=Path(path).absolute()
    for item in (path,*path.parents):
        if item.exists() or item.is_symlink():
            info=item.lstat()
            if item.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
                raise ValueError('Linked packaging path rejected.')
    return path

def relative(value):
    if type(value) is not str or not value or '\\' in value or ':' in value or value.startswith('/'):
        raise ValueError('Invalid package member.')
    parsed=PurePosixPath(value)
    if len(value)>1024 or parsed.as_posix()!=value or any(p in ('','.','..') or p.endswith(('.',' ')) or any(ord(c)<32 or c in '<>\"|?*' for c in p) or re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',p,re.I) for p in parsed.parts):
        raise ValueError('Ambiguous package member.')
    return value

def write(path,value):
    path=plain(path);path.parent.mkdir(parents=True,exist_ok=True)
    raw=(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode('utf8')
    with path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    if path.read_bytes()!=raw:raise RuntimeError('Build record readback failed.')
    return hashlib.sha256(raw).hexdigest()

def copy_verified(source,target,entry):
    source=plain(source);target=plain(target)
    if not source.is_file() or source.stat().st_size!=entry['bytes'] or sha(source)!=entry['sha256']:
        raise RuntimeError('A declared build input changed: '+source.name)
    target.parent.mkdir(parents=True,exist_ok=True)
    with source.open('rb') as incoming,target.open('xb') as outgoing:shutil.copyfileobj(incoming,outgoing,2**20)
    if target.stat().st_size!=entry['bytes'] or sha(target)!=entry['sha256'] or sha(source)!=entry['sha256']:
        raise RuntimeError('Copied build input failed unchanged/readback verification.')

def record(path):return {'bytes':path.stat().st_size,'sha256':sha(path)}

def stage_resources(output):
    sys.path.insert(0,str(ROOT/'ui'))
    from vlui_context import _types
    from vlui_schema import load_bundled_contract
    from vlui_component_contract import load_component_contract
    _types.cache_clear()
    if len(_types())!=72 or len(load_bundled_contract().components)!=49 or len(load_component_contract().schema.components)!=49:
        raise ValueError('Native UI contract resources are incomplete.')
    source=ROOT/'ui_system/runtime/resources.json';data=json.loads(source.read_bytes());pending=[]
    if data.get('resourceVersion')!=1 or len(data.get('resources',[]))!=25:raise ValueError('Invalid UI resource map.')
    for i,row in enumerate(data['resources']):
        name=relative(row['file'])
        if not name.startswith('ui_system/runtime/'):raise ValueError('UI resource outside sanitized runtime.')
        origin=ROOT/name;target='vlui/payload/'+f'r{i:02d}'+origin.suffix
        copy_verified(origin,output/target,row);row['file']=target
    checksum=write(output/'vlui/runtime/resources.json',data)
    # Native validator resources are exact app-owned documents, not old history.
    fixed=['ui_system/runtime/bundled/context-contract.json','ui_system/handoffs/foundation-v1-r1/components-v1.json']
    for prefix in ('ui_system/proposals/contract-v1-r5','ui_system/contracts/component-contract-v1-r1'):
        index=json.loads((ROOT/prefix/'index.json').read_bytes());fixed.append(prefix+'/index.json')
        fixed.extend(prefix+'/'+relative(x['path']) for x in index['files'])
    for name in dict.fromkeys(fixed):copy_verified(ROOT/name,output/name,record(ROOT/name))
    return checksum

def source_snapshot(output):
    output.mkdir(parents=True)
    sources={}
    for origin in sorted((ROOT/'ui').glob('*.py')):
        if origin.stem in RETIRED:raise ValueError('Retired enforcement returned to active source.')
        if excluded_runtime_category(origin.name):raise ValueError('Retired integration returned to active source.')
        raw=origin.read_bytes();tree=ast.parse(raw)
        for node in ast.walk(tree):
            if isinstance(node,ast.ImportFrom) and node.module in RETIRED:raise ValueError('Retired enforcement import in '+origin.name)
        entry=record(origin);copy_verified(origin,output/origin.name,entry);sources[origin.relative_to(ROOT).as_posix()]=entry
    return sources

def stage(output):
    (output/'package/app').mkdir(parents=True)
    sources=source_snapshot(output/'source');resources_sha=stage_resources(output/'resources')
    write(output/'stage.json',{'schema':2,'sources':sources,'resourcesSHA256':resources_sha,
          'version':(ROOT/'product_version.txt').read_text().strip()})

def compiler_environment(environment):
    keep={'SYSTEMROOT','WINDIR','SYSTEMDRIVE','TEMP','TMP','COMSPEC','PATHEXT','PROGRAMFILES','PROGRAMFILES(X86)','USERPROFILE'}
    value={k:v for k,v in os.environ.items() if k.upper() in keep}
    windows=Path(os.environ.get('SystemRoot',r'C:\Windows'))
    value['PATH']=os.pathsep.join((str(environment/'Scripts'),str(windows/'System32'),str(windows)))
    return value

def owned_run(command,log,*,environment=None,timeout=1800,input_bytes=None):
    """Assign a gated compiler root before it may import or freeze anything."""
    from process_job import ProcessJob
    job=ProcessJob(8*1024**3,active_processes=2);process=None;started=time.monotonic()
    try:
        with log.open('xb') as stream:
            process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stream,stderr=subprocess.STDOUT,
                env=environment,cwd=ROOT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            job.assign(process)
            if input_bytes is not None:process.stdin.write(input_bytes);process.stdin.flush()
            process.stdin.close()
            code=process.wait(timeout=timeout)
            query=job.api.QueryInformationJobObject
            query.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_ulong,ctypes.c_void_p];query.restype=ctypes.c_int
            deadline=time.monotonic()+5
            while True:
                accounting=ctypes.create_string_buffer(48)
                if not query(job.handle,1,accounting,48,None):raise ctypes.WinError(ctypes.get_last_error())
                active=struct.unpack('<4q4I',accounting.raw)[6]
                if active==0:break
                if time.monotonic()>deadline:raise RuntimeError('Owned compiler tree retained descendants after root exit.')
                time.sleep(.025)
            if code:raise RuntimeError('Owned build/probe failed; inspect '+str(log))
        return {'pid':process.pid,'exitCode':code,'assignedBeforeGO':input_bytes is not None,'treeEmptyBeforeClose':True,'elapsedSeconds':round(time.monotonic()-started,3)}
    finally:
        if process is not None and process.poll() is None:
            job.terminate();process.wait(timeout=15)
        job.close()

# -S keeps .pth files out of the compiler. Tell binary analysis which directory
# owns the wheels as well, or it collects a second copy of NumPy's OpenBLAS DLL
# at the package root in addition to the original in numpy.libs.
FREEZE_BOOTSTRAP = (
    "import sys, os, site; assert sys.stdin.buffer.readline(64)==b'COMMUNITY-FREEZE-GO\\n'; "
    "sys.path.insert(0,sys.argv[1]); site.PREFIXES.append(os.path.dirname(os.path.dirname(sys.argv[1]))); "
    "from PyInstaller.__main__ import run; run(sys.argv[2:])"
)


def freeze(output,label,entry,*,environment,onefile=False,hidden=(),exclude=(),collect=(),data=(),windowed=False,source=None,phase_name=None):
    source=source or output/'source';phase=output/(phase_name or label);phase.mkdir()
    print('Freezing fresh unrestricted component:',label,flush=True)
    arguments=['--noconfirm','--clean','--windowed' if windowed else '--console','--onefile' if onefile else '--onedir',
        '--name',label,'--distpath',str(phase/'d'),'--workpath',str(phase/'w'),'--specpath',str(phase/'s'),'--paths',str(source)]
    for name in hidden:arguments+=['--hidden-import',name]
    for name in exclude:arguments+=['--exclude-module',name]
    for name in collect:arguments+=['--collect-all',name]
    for origin,target in data:arguments+=['--add-data',str(origin)+os.pathsep+target]
    if windowed:arguments+=['--icon',str(ROOT/'assets/VaporLock.ico')]
    arguments.append(str(source/entry))
    command=[str(Path(getattr(sys,'_base_executable',sys.executable))),'-I','-S','-B','-c',FREEZE_BOOTSTRAP,str(environment/'Lib/site-packages'),*arguments]
    compiler_env=compiler_environment(environment)
    compiler_env['PYINSTALLER_CONFIG_DIR']=str(phase/'compiler-cache')
    result=owned_run(command,phase/'freeze.log',environment=compiler_env,input_bytes=b'COMMUNITY-FREEZE-GO\n')
    write(phase/'completion.json',result)
    return phase/'d'/((label+'.exe') if onefile else label)

def qt_fix(bundle,environment):
    internal=bundle/'_internal';qt=environment/'Lib/site-packages/PySide6'
    names=VC_NAMES
    for path in internal.rglob('icu*.dll'):path.unlink()
    for path in internal.rglob('*'):
        if path.is_file() and excluded_qt_module(path.relative_to(internal).as_posix()):
            plain(path).unlink()
    for path in internal.rglob('*.dll'):
        if path.name.lower() in names:shutil.copy2(qt/path.name, path)
    for name in names:
        origin=qt/name
        if origin.is_file():shutil.copy2(origin,internal/name)


def verify_numpy_layout(members):
    names = {str(name).replace('\\','/').casefold() for name in members}
    for name in names:
        if name.startswith('libscipy_openblas') and name.endswith('.dll') and 'numpy.libs/'+name in names:
            raise RuntimeError('Duplicate OpenBLAS library at package root and in numpy.libs.')


def prune_unused_qml(internal):
    """Qt's virtual keyboard pulls these into the native Widgets build."""
    import pefile  # already required by the Windows freezer
    binaries = [path for path in internal.rglob('*') if path.suffix.lower() in ('.dll','.pyd','.exe')]
    orphaned = [path for path in binaries if path.name.lower() in {
        'qt6qml.dll', 'qt6qmlmeta.dll', 'qt6qmlmodels.dll', 'qt6qmlworkerscript.dll', 'qt6quick.dll'}]
    if not orphaned:
        return
    names = {path.name.lower().encode('ascii') for path in orphaned}
    for path in binaries:
        if path in orphaned:
            continue
        with pefile.PE(str(path), fast_load=True) as pe:
            pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT'],
                                                   pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT']])
            for field in ('DIRECTORY_ENTRY_IMPORT','DIRECTORY_ENTRY_DELAY_IMPORT'):
                if any(entry.dll.lower() in names for entry in getattr(pe,field,())):
                    return  # keep the entire set if any retained plugin needs it
    for path in orphaned:
        plain(path).unlink()


SETTINGS208_ASSET_NAMES = (
    'Inter-Regular.ttf', 'Inter-Bold.ttf', 'DMMono-Regular.ttf',
    'Barlow-Condensed-BoldItalic.ttf', 'Inter-OFL.txt', 'DMMono-OFL.txt',
    'Barlow-OFL.txt', 'vapor-reference.png', 'vapor-map.png', 'REFERENCE_ASSETS.json',
    'switch-on.svg', 'switch-off.svg',
)


def settings208_assets_data(output):
    """Freeze an independent, verified snapshot of the supplied design assets."""
    origin=plain(ROOT/'assets/settings208')
    reference=json.loads(plain(origin/'REFERENCE_ASSETS.json').read_bytes())
    declared={row['file']:row for row in (*reference['fonts'], reference['background'], reference['backdrop_cache'], *reference.get('switches',()))}
    if set(declared)!={name for name in SETTINGS208_ASSET_NAMES if name.endswith(('.ttf','.png','.svg'))}:
        raise ValueError('Settings reference asset selection differs.')
    if {row.get('role') for row in reference['fonts']}!={'UI','Strong','Mono','Slant'}:
        raise ValueError('Settings reference font roles differ.')
    destination=plain(output/'gui-settings-assets/settings208')
    for name in SETTINGS208_ASSET_NAMES:
        path=plain(origin/name)
        identity=record(path)
        if name in declared and identity!={key:declared[name][key] for key in ('bytes','sha256')}:
            raise ValueError('Settings reference asset identity differs: '+name)
        if name.endswith('-OFL.txt') and b'SIL OPEN FONT LICENSE Version 1.1' not in path.read_bytes():
            raise ValueError('Settings reference font license is missing.')
        target=destination/name
        if target.exists():
            if record(plain(target))!=identity:
                raise ValueError('Prepared settings asset changed; prepare a fresh output.')
        else:
            copy_verified(path,target,identity)
    return [(destination,'assets/settings208')]


def freeze_gui(output):
    plan=json.loads((output/'stage.json').read_bytes());source=output/'gui-source';environment=ROOT/'.venv'
    if (output/'gui-plan.json').is_file():
        gui=json.loads((output/'gui-plan.json').read_bytes())
        for name,entry in gui['sources'].items():
            if record(ROOT/name)!=entry or record(source/Path(name).name)!=entry:raise RuntimeError('GUI snapshot changed; prepare a fresh output.')
        resources_sha=gui['resourcesSHA256'];sources=gui['sources']
        if sha(output/'gui-resources/vlui/runtime/resources.json')!=resources_sha:raise RuntimeError('Prepared GUI resources changed.')
    else:
        sources=source_snapshot(source);resources_sha=stage_resources(output/'gui-resources')
        write(output/'gui-plan.json',{'sources':sources,'resourcesSHA256':resources_sha,'version':plan['version']})
    plan={**plan,'sources':sources,'resourcesSHA256':resources_sha}
    (source/'product_build.py').write_text("EDITION='premium'\nPRODUCT_VERSION="+repr(plan['version'])+'\nVLUI_RESOURCE_MANIFEST_SHA256='+repr(plan['resourcesSHA256'])+'\n',encoding='utf8')
    data=[(output/'gui-resources/vlui','vlui'),(output/'gui-resources/ui_system','ui_system')]
    for name in ('VaporLock.ico','VaporLock.png','switch-on.svg','switch-off.svg','targeting-sample.png','check-dark.svg','check-light.svg','arrow-up-dark.svg','arrow-down-dark.svg','arrow-up-light.svg','arrow-down-light.svg'):
        origin=ROOT/'assets'/name
        if origin.is_file():data.append((origin,'assets'))
    if (ROOT/'assets'/'icons').is_dir():data.append((ROOT/'assets'/'icons','assets/icons'))
    data.extend(settings208_assets_data(output))
    for language in ('de','fr','ru','zh_CN'):data.append((environment/'Lib/site-packages/PySide6/translations'/('qtbase_'+language+'.qm'),'translations'))
    bundle=freeze(output,'VaporLockControlCenter','vapor_lock_gui.py',environment=environment,windowed=True,
        hidden=GUI_HIDDEN,collect=('xxhash',),data=data,source=source,phase_name='g-'+uuid.uuid4().hex[:6],
        exclude=GUI_EXCLUDE)
    qt_fix(bundle,environment)
    prune_unused_qml(bundle/'_internal')
    verify_numpy_layout(path.relative_to(bundle/'_internal') for path in (bundle/'_internal').rglob('*.dll'))
    verify_release_runtime_member(bundle/'VaporLockControlCenter.exe','VaporLockControlCenter.exe')
    target=output/'package/app';target.mkdir(exist_ok=True)
    for member in bundle.iterdir():
        if member.is_dir():shutil.copytree(member,target/member.name)
        else:shutil.copy2(member,target/member.name)
    write(output/'gui-complete.json',{'executableSHA256':sha(target/'VaporLockControlCenter.exe'),'version':plan['version']})

def freeze_helpers(output):
    source=output/'source';destination=output/'package/app'
    helpers=[('VaporLockAccelerationSetup','acceleration_install.py','.venv',(),())]
    results={}
    for name,entry,env,collect,data in helpers:
        artifact=freeze(output,name,entry,environment=ROOT/env,onefile=True,collect=collect,data=data)
        verify_release_runtime_member(artifact,artifact.name)
        shutil.copy2(artifact,destination/artifact.name);results[name]=sha(destination/artifact.name)
    motion=freeze_motion(output, source=source)
    results[motion.stem]=sha(motion)
    write(output/'helpers-complete.json',results)


def stage_motion_assets(output):
    vendor=ROOT/'third_party/abcurves'
    assets=verified_assets(vendor)
    target=output/'motion-assets/third_party/abcurves'
    for name, identity in assets.items():
        copy_verified(vendor/name,target/name,identity)
    if verified_assets(target)!=assets:
        raise RuntimeError('Prepared ABCurves asset closure differs.')
    return target,assets


def freeze_motion(output, *, source=None, standalone=False):
    """Build only the optional numerical helper; never start pointer output."""
    environment=Path(os.environ.get('VL_BUILD_ENVS', ROOT)).resolve()/'.venv-motion'
    site=environment/'Lib/site-packages'
    import importlib.metadata
    installed={dist.metadata['Name'].lower():dist.version
               for dist in importlib.metadata.distributions(path=[str(site)])}
    required={'numpy':'2.5.4','onnxruntime':'1.24.4','pyinstaller':'6.22.3'}
    if any(installed.get(name)!=version for name,version in required.items()):
        raise ValueError('Prepare Python 3.12 x64 .venv-motion with requirements-motion.txt first.')
    if source is None:
        source=output/'motion-source';source.mkdir()
        identity=record(ROOT/'ui/abcurves_worker.py')
        copy_verified(ROOT/'ui/abcurves_worker.py',source/'abcurves_worker.py',identity)
    else:
        identity=record(source/'abcurves_worker.py')
    target,assets=stage_motion_assets(output)
    # Upstream source is deliberately data: its public factory imports the fixed
    # vendor closure at runtime. Numerical extension modules need freeze hooks.
    notice_data=((site/'numpy-2.5.4.dist-info/licenses/LICENSE.txt','motion-licenses/numpy'),
                 (site/'onnxruntime/LICENSE','motion-licenses/onnxruntime'),
                 (site/'onnxruntime/ThirdPartyNotices.txt','motion-licenses/onnxruntime'))
    data=((target,'third_party/abcurves'),*notice_data)
    artifact=freeze(output,'VaporLockMotionTools','abcurves_worker.py',environment=environment,
                    source=source,onefile=True,hidden=('numpy','onnxruntime'),data=data)
    verify_release_runtime_member(artifact,artifact.name)
    from PyInstaller.archive.readers import CArchiveReader
    reader=CArchiveReader(str(artifact))
    verify_numpy_layout(reader.toc)
    names={name.replace('\\','/'):name for name in reader.toc}
    for name, expected in assets.items():
        member='third_party/abcurves/'+name
        raw=reader.extract(names[member])
        if len(raw)!=expected['bytes'] or hashlib.sha256(raw).hexdigest()!=expected['sha256']:
            raise RuntimeError('Frozen ABCurves asset differs: '+name)
    if record(ROOT/'ui/abcurves_worker.py')!=identity or verified_assets(target)!=assets:
        raise RuntimeError('Motion helper input changed while freezing.')
    package=output if standalone else output/'package'
    destination=package if standalone else package/'app'
    destination.mkdir(parents=True,exist_ok=True)
    copy_verified(artifact,destination/artifact.name,record(artifact))
    for name in ('LICENSE','DATASET_LICENSE.md','UPSTREAM.json'):
        copy_verified(target/name,package/'information/third-party/abcurves'/name,assets[name])
    for path, folder in notice_data:
        copy_verified(path,package/'information/third-party'/folder/path.name,record(path))
    write(destination/'MOTION_BUILD.json',{'schema_version':1,'upstream_commit':ABCURVES_COMMIT,
        'worker':identity,'assets':assets,'environment':required,'executable':record(destination/artifact.name)})
    return destination/artifact.name

def component_sources(output):
    """Verify the authored files actually present in completed PyInstaller analyses."""
    plan=json.loads((output/'stage.json').read_bytes());sources=plan['sources'];result={}
    gui_plan=json.loads((output/'gui-plan.json').read_bytes()) if (output/'gui-plan.json').is_file() else None
    def strings(value):
        if isinstance(value,str):yield value
        elif isinstance(value,(tuple,list)):
            for item in value:yield from strings(item)
        elif isinstance(value,dict):
            for key,item in value.items():yield from strings(key);yield from strings(item)
    for analysis in output.rglob('Analysis-00.toc'):
        raw=analysis.read_bytes()
        if len(raw)>16*1024**2:raise ValueError('Compiler analysis exceeds bound.')
        values=ast.literal_eval(raw.decode('utf8'));names=set()
        is_gui='VaporLockControlCenter' in analysis.parts
        selected_sources=gui_plan['sources'] if is_gui else sources
        selected_root=output/('gui-source' if is_gui else 'source')
        for value in strings(values):
            try:
                path=Path(value)
                if not path.is_absolute():continue
                relative_name=path.relative_to(selected_root).as_posix()
            except (ValueError,OSError):continue
            if '/' not in relative_name and relative_name.endswith('.py') and relative_name!='product_build.py':names.add('ui/'+relative_name)
        if not names:raise RuntimeError('Compiler analysis has no authored source closure.')
        for name in names:
            if name not in selected_sources or record(ROOT/name)!=selected_sources[name]:raise RuntimeError('An imported component source changed: '+name)
        result[analysis.relative_to(output).as_posix()]={name:selected_sources[name] for name in sorted(names)}
    if not result:raise RuntimeError('No completed compiler analysis.')
    return result


def audit_components(output):
    result=component_sources(output)
    write(output/'component-source-audit.json',{'schema':1,'analyses':result,'checkedAtUnix':int(time.time())})
    return result


def verify_inputs(output):
    plan_path=output/'gui-plan.json' if (output/'gui-plan.json').is_file() else output/'stage.json'
    plan=json.loads(plan_path.read_bytes())
    if list(output.rglob('Analysis-00.toc')):
        component_sources(output)
    else:
        for name,entry in plan['sources'].items():
            if record(ROOT/name)!=entry:raise RuntimeError('Authored source changed during packaging: '+name)
    resources='gui-resources' if plan_path.name=='gui-plan.json' else 'resources'
    if sha(output/resources/'vlui/runtime/resources.json')!=plan['resourcesSHA256']:raise RuntimeError('Prepared UI changed.')


def probe_environment(output):
    result=compiler_environment(ROOT/'.venv')
    for key,leaf in (('LOCALAPPDATA','local'),('APPDATA','roaming'),('USERPROFILE','user'),('TEMP','temp'),('TMP','temp')):
        path=output/'private-probe-state'/leaf;path.mkdir(parents=True,exist_ok=True);result[key]=str(path)
    return result


def probe(output):
    """Dependency/readiness probes only: no capture, output, model or GPU workload."""
    from PyInstaller.archive.readers import CArchiveReader
    package=output/'package';directory=output/'probes';directory.mkdir()
    gui=json.loads((output/'gui-plan.json').read_bytes())
    environment=probe_environment(output)
    owned_run([str(package/'app/VaporLockControlCenter.exe'),'--verify-qt-startup',str(directory/'qt-startup.json')],directory/'qt-startup.log',environment=environment,timeout=90)
    report=json.loads((directory/'qt-startup.json').read_bytes())
    if (report.get('edition'),report.get('version'),report.get('resource_manifest_sha256'),report.get('fixed_resources'))!=('premium',gui['version'],gui['resourcesSHA256'],25):raise RuntimeError('Frozen GUI metadata mismatch.')
    if report.get('platform')!='windows' or report.get('rendered') is not True or report.get('product_controls_created') is not False:raise RuntimeError('Frozen GUI dependency probe failed.')
    for name,value in report['modules'].items():
        loaded=Path(value).resolve()
        if name=='icuuc.dll':
            if loaded!=(Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/icuuc.dll').resolve():raise RuntimeError('GUI imported non-system ICU.')
        elif not loaded.is_relative_to((package/'app/_internal').resolve()):raise RuntimeError('GUI relied on an external native runtime.')
    modules={}
    for executable in ('VaporLockControlCenter.exe','VaporLockAccelerationSetup.exe','VaporLockMotionTools.exe'):
        reader=CArchiveReader(str(package/'app'/executable));pyz=next(k for k in reader.toc if k.endswith('.pyz'));names=reader.open_embedded_archive(pyz).toc
        if RETIRED.intersection(names):raise RuntimeError('Retired enforcement appeared in frozen component.')
        modules[executable]={'sha256':sha(package/'app'/executable),'retiredModulesAbsent':True}
    write(output/'frozen-probes.json',{'schema':1,'guiDependencyPass':True,'frozenModules':modules,'gpuWorkloadExecuted':False,'captureExecuted':False,'controllerInstalled':False})
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--phase',choices=('stage','gui','helpers','motion','audit','probe','all'),default='all')
    a=p.parse_args()
    if sys.version_info[:2]!=(3,12):p.error('The packaged runtime ABI requires Python 3.12 x64.')
    output=plain(a.output)
    if a.phase=='motion':
        if output.parent!=ROOT/'build' or not output.name.startswith('abcurves-motion'):
            p.error('Use a fresh build/abcurves-motion[-<nonce>] output.')
        if output.exists():p.error('Fresh motion output already exists.')
        output.mkdir()
        artifact=freeze_motion(output,standalone=True)
        print('Motion helper:',artifact,flush=True)
        return
    if output.parent!=ROOT/'build' or not output.name.startswith('community-bundle-'):p.error('Use a fresh build/community-bundle-<nonce> output.')
    if a.phase in ('stage','all'):
        if output.exists():p.error('Fresh stage output already exists; preserve prior evidence.')
        output.mkdir()
        stage(output)
    if a.phase in ('gui','all'):freeze_gui(output)
    if a.phase in ('helpers','all'):freeze_helpers(output)
    if a.phase=='probe':probe(output)
    if a.phase=='audit':audit_components(output)
    else:verify_inputs(output)
    print('Community bundle phase completed:',a.phase,flush=True)

if __name__=='__main__':main()
