[CmdletBinding()]
param([switch]$InstallDependencies, [switch]$CloudCPU, [switch]$CloudDML, [switch]$CloudCUDA,
      [switch]$AnnotationDML, [switch]$AnnotationCUDA,
      [switch]$SkipNativeBuild, [switch]$NativeDirectML, [switch]$SyntheticOnly, [switch]$RefreshManifests,
      [string]$OnnxRoot, [string]$DirectMlOrtRoot, [string]$DirectMlRoot,
      [string]$TensorRtRoot, [string]$CudaToolkit,
      [ValidatePattern('^https://download\.pytorch\.org/whl/cu[0-9]+$')][string]$TorchCUDAIndex = 'https://download.pytorch.org/whl/cu130')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if ($SkipNativeBuild -and ($NativeDirectML -or $SyntheticOnly -or $OnnxRoot -or $DirectMlOrtRoot -or $DirectMlRoot -or $TensorRtRoot -or $CudaToolkit)) {
    throw 'Remove -SkipNativeBuild when selecting native build options.'
}
function Checked([string]$exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed: $exe" }
}
if ($InstallDependencies) {
    if (-not (Test-Path -LiteralPath $python)) { Checked 'py.exe' @('-3.12','-m','venv',(Join-Path $root '.venv')) }
    Checked $python @('-I','-m','pip','install','-r',(Join-Path $root 'requirements-community.txt'))
}
if (-not (Test-Path -LiteralPath $python)) { throw 'Run with -InstallDependencies after installing Python 3.12 x64.' }
foreach ($kind in @('dml','cuda')) {
    if (($kind -eq 'dml' -and -not $AnnotationDML) -or ($kind -eq 'cuda' -and -not $AnnotationCUDA)) { continue }
    $venv = Join-Path $root ('.venv-annotation-' + $kind)
    $workerPython = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $workerPython)) { Checked $python @('-I','-m','venv',$venv) }
    # Keep the two Python providers separate and matched to the native runtime pins.
    $wheel = if ($kind -eq 'cuda') { 'onnxruntime-gpu==1.29.0' } else { 'onnxruntime-directml==1.24.4' }
    Checked $workerPython @('-I','-m','pip','install','--only-binary=:all:', $wheel,
        'numpy>=1.26,<3','Pillow>=10,<14','xxhash','pyinstaller==6.22.3')
}
if ($InstallDependencies -or $CloudCPU -or $CloudDML -or $CloudCUDA) {
    # Workers use -I -S and only import from the fixed application and provider folders.
    $common = Join-Path $root '.venv\Lib\site-packages'
    if (-not (Test-Path -LiteralPath (Join-Path $common 'PIL\__init__.py')) -or
        -not (Test-Path -LiteralPath (Join-Path $common 'numpy\__init__.py'))) {
        Checked $python @('-I','-m','pip','install','--ignore-installed','numpy>=1.26,<3','Pillow>=10,<14')
    }
}
foreach ($kind in @('cpu','dml','cuda')) {
    $requested = ($kind -eq 'cpu' -and ($CloudCPU -or $CloudDML -or $CloudCUDA)) -or ($kind -eq 'dml' -and $CloudDML) -or ($kind -eq 'cuda' -and $CloudCUDA)
    if (-not $requested) { continue }
    $venv = Join-Path $root ('.venv-cloud-' + $kind)
    $workerPython = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $workerPython)) { Checked $python @('-I','-m','venv',$venv) }
    Checked $workerPython @('-I','-m','pip','install','numpy>=1.26,<3','Pillow>=10,<14','PyYAML>=6,<7','packaging','onnx','opencv-python-headless')
    if ($kind -eq 'dml') { Checked $workerPython @('-I','-m','pip','install','onnxruntime-directml') }
    elseif ($kind -eq 'cpu') {
        Checked $workerPython @('-I','-m','pip','install','torch','torchvision','--index-url','https://download.pytorch.org/whl/cpu')
        Checked $workerPython @('-I','-m','pip','install','onnxruntime')
    } else { Checked $workerPython @('-I','-m','pip','install','torch','torchvision','--index-url',$TorchCUDAIndex) }
}
if ($RefreshManifests) {
    Checked $python @('-I','-B',(Join-Path $root 'tools\refresh_public_manifests.py'))
}
if (-not $SkipNativeBuild) {
    $nativeArguments = @('-I','-B',(Join-Path $root 'tools\build_public_client.py'))
    if ($NativeDirectML) { $nativeArguments += '--native-directml' }
    if ($SyntheticOnly) { $nativeArguments += '--synthetic-only' }
    if ($OnnxRoot) { $nativeArguments += @('--onnx-root', $OnnxRoot) }
    if ($DirectMlOrtRoot) { $nativeArguments += @('--dml-root', $DirectMlOrtRoot) }
    if ($DirectMlRoot) { $nativeArguments += @('--directml-root', $DirectMlRoot) }
    if ($TensorRtRoot) { $nativeArguments += @('--tensorrt-root', $TensorRtRoot) }
    if ($CudaToolkit) { $nativeArguments += @('--cuda-toolkit', $CudaToolkit) }
    Checked $python $nativeArguments
}
Write-Host 'Source preparation finished. Run RunGui.bat. Optional driver/test-suite dependencies are documented in README.md.'
