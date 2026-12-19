[CmdletBinding()]
param([switch]$InstallDependencies,
      [switch]$SkipNativeBuild, [switch]$NativeDirectML, [switch]$SyntheticOnly, [switch]$RefreshManifests,
      [string]$OnnxRoot, [string]$DirectMlOrtRoot, [string]$DirectMlRoot,
      [string]$TensorRtRoot, [string]$CudaToolkit)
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
