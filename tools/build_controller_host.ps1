[CmdletBinding(DefaultParameterSetName = "HostBuild")]
param(
    [string]$OutputDirectory = "",
    [Parameter(ParameterSetName = "HostBuild")]
    [string]$SignedDriverDirectory = "",
    [Parameter(ParameterSetName = "SigningInputs", Mandatory = $true)]
    [switch]$PrepareDriverSigningInputs,
    [Parameter(ParameterSetName = "HostBuild")]
    [switch]$Clean
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$env:DOTNET_CLI_TELEMETRY_OPTOUT = "1"
$env:DOTNET_GENERATE_ASPNET_CERTIFICATE = "false"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BuildRoot = Join-Path $ProjectRoot "build"
$ProductVersion = (Get-Content -LiteralPath (Join-Path $ProjectRoot "product_version.txt") -Raw).Trim()
if (-not $OutputDirectory) {
    $outputName = if ($PrepareDriverSigningInputs) { "controller-signing-inputs" } else { "controller-host-$ProductVersion" }
    $OutputDirectory = Join-Path $BuildRoot $outputName
}
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory).TrimEnd([char[]]'\/')
if (-not $OutputDirectory.StartsWith("$BuildRoot\", [StringComparison]::OrdinalIgnoreCase)) {
    throw "Controller build output must be below $BuildRoot."
}
$CacheRoot = Join-Path $BuildRoot "dependency-cache"
$ToolchainRoot = Join-Path $BuildRoot "toolchain"
$DependencyRoot = Join-Path $BuildRoot "controller-host-deps"
$HostProject = Join-Path $ProjectRoot "controller_host\VaporLockControllerHost.csproj"

$DotnetSdkVersion = "10.0.115"
$DotnetArchiveName = "dotnet-sdk-$DotnetSdkVersion-win-x64.zip"
$DotnetUrl = "https://builds.dotnet.microsoft.com/dotnet/Sdk/$DotnetSdkVersion/$DotnetArchiveName"
$DotnetSha512 = "f9547ed219c7bb08603adc1eea8bd92f21a02b684dd4088131f89cede677326bcfa84960a027d01e0c51091eaf27d4f41aa38a51ff15abc271c1025bc5df198e"

$HidMaestroVersion = "1.7.3"
$HidMaestroArchiveName = "HIDMaestro-v$HidMaestroVersion.zip"
$HidMaestroUrl = "https://github.com/hifihedgehog/HIDMaestro/releases/download/v$HidMaestroVersion/$HidMaestroArchiveName"
$HidMaestroSha256 = "A337DDC70E90FF969DEAAAAD8C3F3F8B7A0EE5B61A6A9FF6183CA35950BD8503"
$HidMaestroCoreSha256 = "95C6D3EC0D41CD7B3ADDA80DA3FFBCD19C9466CC50E08A973C7745A16C7E0BDE"
$UsbArchiveName = "HIDMaestro-v2.3.0.zip"
$UsbArchiveUrl = "https://github.com/hifihedgehog/HIDMaestro/releases/download/v2.3.0/$UsbArchiveName"
$UsbArchiveSha256 = "FDDB61B76D076AA2CF508A46C1E30E23AA75B4AE622D52B15E7259959FD12295"

function Get-HashText {
    param([Parameter(Mandatory = $true)][string]$Path, [Parameter(Mandatory = $true)][string]$Algorithm)
    return (Get-FileHash -LiteralPath $Path -Algorithm $Algorithm).Hash.ToUpperInvariant()
}

function Get-VerifiedDownload {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][string]$Algorithm,
        [Parameter(Mandatory = $true)][string]$ExpectedHash
    )
    if ((Test-Path -LiteralPath $Destination) -and (Get-HashText $Destination $Algorithm) -eq $ExpectedHash) {
        return
    }
    $partial = "$Destination.part"
    Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
    Write-Host "Downloading $(Split-Path -Leaf $Destination)..."
    Invoke-WebRequest -Uri $Url -OutFile $partial -UseBasicParsing
    $actual = Get-HashText $partial $Algorithm
    if ($actual -ne $ExpectedHash) {
        Remove-Item -LiteralPath $partial -Force -ErrorAction SilentlyContinue
        throw "The downloaded dependency did not match its expected $Algorithm hash."
    }
    Move-Item -LiteralPath $partial -Destination $Destination -Force
}

function Expand-ArchiveFresh {
    param([Parameter(Mandatory = $true)][string]$Archive, [Parameter(Mandatory = $true)][string]$Destination)
    if (Test-Path -LiteralPath $Destination) {
        Remove-GeneratedDirectory $Destination
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($Archive, $Destination)
}

function Remove-GeneratedDirectory {
    param([string]$Path)
    $directory = Get-Item -LiteralPath $Path
    if (-not $directory.PSIsContainer -or -not $directory.FullName.StartsWith(
        "$BuildRoot\", [StringComparison]::OrdinalIgnoreCase)) {
        throw "Only generated directories below $BuildRoot can be cleared."
    }
    for ($parent = $directory; $null -ne $parent; $parent = $parent.Parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "The controller builder refuses to clear a linked directory."
        }
    }
    Remove-Item -LiteralPath $directory.FullName -Recurse -Force
}

New-Item -ItemType Directory -Path $CacheRoot, $ToolchainRoot -Force | Out-Null

$DotnetRoot = Join-Path $ToolchainRoot "dotnet-$DotnetSdkVersion"
$Dotnet = Join-Path $DotnetRoot "dotnet.exe"
if (-not (Test-Path -LiteralPath (Join-Path $DotnetRoot "sdk\$DotnetSdkVersion\dotnet.dll"))) {
    $DotnetArchive = Join-Path $CacheRoot $DotnetArchiveName
    Get-VerifiedDownload $DotnetUrl $DotnetArchive "SHA512" $DotnetSha512
    Expand-ArchiveFresh $DotnetArchive $DotnetRoot
}
if (-not (Test-Path -LiteralPath $Dotnet)) {
    throw "The bundled .NET SDK could not be prepared."
}

$HidArchive = Join-Path $CacheRoot $HidMaestroArchiveName
Get-VerifiedDownload $HidMaestroUrl $HidArchive "SHA256" $HidMaestroSha256
Add-Type -AssemblyName System.IO.Compression.FileSystem
New-Item -ItemType Directory -Path $DependencyRoot -Force | Out-Null
$archive = [IO.Compression.ZipFile]::OpenRead($HidArchive)
try {
    foreach ($filename in @("HIDMaestro.Core.dll", "Microsoft.Windows.SDK.NET.dll", "WinRT.Runtime.dll", "LICENSE", "THIRD-PARTY-NOTICES.txt")) {
        $entry = $archive.Entries | Where-Object FullName -in @($filename, "HIDMaestroTest\$filename", "HIDMaestroTest/$filename") |
            Select-Object -First 1
        if ($null -eq $entry) {
            throw "The verified HIDMaestro package did not contain $filename."
        }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $DependencyRoot $filename), $true)
    }
}
finally {
    $archive.Dispose()
}
$CoreDll = Join-Path $DependencyRoot "HIDMaestro.Core.dll"
if ((Get-HashText $CoreDll "SHA256") -ne $HidMaestroCoreSha256) {
    throw "The HIDMaestro core assembly did not match its pinned integrity hash."
}

if ((Test-Path -LiteralPath $OutputDirectory) -and -not $Clean) {
    if ($PrepareDriverSigningInputs) {
        throw "The signing input folder already exists. Select a new -OutputDirectory under build."
    }
    throw "Controller output already exists. Use -Clean to rebuild a generated directory under build."
}

$env:DOTNET_MULTILEVEL_LOOKUP = "0"
$env:DOTNET_SKIP_FIRST_TIME_EXPERIENCE = "1"
$resourceMap = Join-Path $ProjectRoot "controller_host\hidmaestro_integration\EmbeddedResources.props"
$resources = Join-Path $DependencyRoot "resources"
& $Dotnet run --file (Join-Path $PSScriptRoot "restore_controller_resources.cs") -- $CoreDll $resourceMap $resources
if ($LASTEXITCODE -ne 0) {
    throw "The required resources could not be restored from the verified HIDMaestro assembly."
}

if ($PrepareDriverSigningInputs) {
    $packages = [ordered]@{
        hidmaestro = @("hidmaestro.inf", "HIDMaestro.dll")
        hidmaestro_xusb = @("hidmaestro_xusb.inf", "HMXInput.dll")
    }
    [xml]$driverResourceMap = Get-Content -LiteralPath (Join-Path $ProjectRoot "controller_host\ControllerResources.props") -Raw
    $staging = Join-Path $BuildRoot "controller-signing-inputs-$([Guid]::NewGuid().ToString('N'))"
    try {
        $checksums = foreach ($package in $packages.GetEnumerator()) {
            $folder = Join-Path $staging $package.Key
            New-Item -ItemType Directory -Path $folder -Force | Out-Null
            foreach ($name in $package.Value) {
                $resource = $driverResourceMap.Project.ItemGroup.EmbeddedResource |
                    Where-Object LogicalName -CEQ "VaporLock.ControllerResources.$name"
                if (@($resource).Count -ne 1) { throw "Missing or ambiguous driver resource: $name" }
                $restored = Join-Path $resources ([IO.Path]::GetFileName($resource.Include))
                $target = Join-Path $folder $name
                $hash = Get-HashText $restored "SHA256"
                Copy-Item -LiteralPath $restored -Destination $target
                if ((Get-HashText $target "SHA256") -ne $hash) { throw "Driver input copy mismatch: $name" }
                "$($hash.ToLowerInvariant())  $($package.Key)/$name"
            }
        }
        $checksums | Set-Content -LiteralPath (Join-Path $staging "SHA256SUMS.txt") -Encoding ASCII
        Copy-Item -LiteralPath (Join-Path $DependencyRoot "LICENSE") -Destination (Join-Path $staging "HIDMAESTRO-LICENSE.txt")
        Copy-Item -LiteralPath (Join-Path $DependencyRoot "THIRD-PARTY-NOTICES.txt") -Destination (Join-Path $staging "HIDMAESTRO-THIRD-PARTY-NOTICES.txt")
        $outputParent = [IO.Directory]::CreateDirectory((Split-Path -Parent $OutputDirectory))
        for ($parent = $outputParent; $null -ne $parent; $parent = $parent.Parent) {
            if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Signing input output directory must be a regular build directory." }
        }
        [IO.Directory]::Move($staging, $OutputDirectory)
    }
    finally {
        if (Test-Path -LiteralPath $staging) { Remove-GeneratedDirectory $staging }
    }
    Write-Host "Unsigned driver signing inputs are ready at $OutputDirectory"
    return
}

$usbDependencyRoot = Join-Path $DependencyRoot "usbip"
$usbArchivePath = Join-Path $CacheRoot $UsbArchiveName
Get-VerifiedDownload $UsbArchiveUrl $usbArchivePath "SHA256" $UsbArchiveSha256
New-Item -ItemType Directory -Path $usbDependencyRoot -Force | Out-Null
$usbArchive = [IO.Compression.ZipFile]::OpenRead($usbArchivePath)
try {
    foreach ($filename in @("HIDMaestro.Core.dll", "Microsoft.Windows.SDK.NET.dll", "WinRT.Runtime.dll", "LICENSE", "THIRD-PARTY-NOTICES.txt")) {
        $entry = $usbArchive.GetEntry($filename)
        if ($null -eq $entry) { $entry = $usbArchive.GetEntry("HIDMaestroTest/$filename") }
        if ($null -eq $entry) { throw "The verified HIDMaestro USB transport archive did not contain $filename." }
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $usbDependencyRoot $filename), $true)
    }
}
finally { $usbArchive.Dispose() }

$PublishDirectory = Join-Path $BuildRoot "controller-host-$([Guid]::NewGuid().ToString('N'))"
$driverRoot = ""
if ($SignedDriverDirectory) {
    $driverRoot = (Resolve-Path -LiteralPath $SignedDriverDirectory).Path
    foreach ($name in @("hidmaestro.inf", "hidmaestro_xusb.inf", "hidmaestro.cat", "hidmaestro_xusb.cat", "HIDMaestro.dll", "HMXInput.dll")) {
        $file = Get-Item -LiteralPath (Join-Path $driverRoot $name)
        if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $file.Length -lt 1 -or $file.Length -gt 16MB) {
            throw "Invalid signed controller package member: $name"
        }
    }
}
try {
    & $Dotnet publish $HostProject `
        --configuration Release `
        --runtime win-x64 `
        --self-contained true `
        --output $PublishDirectory `
        "-p:HIDMaestroDependencyRoot=$DependencyRoot" `
        "-p:ControllerSignedDriverRoot=$driverRoot" `
        "-p:PublishReadyToRun=false"
    if ($LASTEXITCODE -ne 0) {
        throw "The Xbox One-compatible controller host failed to build."
    }

    Get-ChildItem -LiteralPath $PublishDirectory -Filter "*.pdb" -File | Remove-Item -Force
    Copy-Item -LiteralPath (Join-Path $DotnetRoot "LICENSE.txt") -Destination (Join-Path $PublishDirectory "DOTNET-LICENSE.txt")
    Copy-Item -LiteralPath (Join-Path $DotnetRoot "ThirdPartyNotices.txt") -Destination (Join-Path $PublishDirectory "DOTNET-THIRD-PARTY-NOTICES.txt")
    foreach ($notice in @("LICENSE", "THIRD-PARTY-NOTICES.txt")) {
        $source = Join-Path $DependencyRoot $notice
        if (Test-Path -LiteralPath $source) {
            $name = if ($notice -eq "LICENSE") { "HIDMAESTRO-LICENSE.txt" } else { "HIDMAESTRO-$notice" }
            Copy-Item -LiteralPath $source -Destination (Join-Path $PublishDirectory $name) -Force
        }
    }
    Copy-Item -LiteralPath (Join-Path $usbDependencyRoot "LICENSE") -Destination (Join-Path $PublishDirectory "HIDMAESTRO-USB-LICENSE.txt")
    Copy-Item -LiteralPath (Join-Path $usbDependencyRoot "THIRD-PARTY-NOTICES.txt") -Destination (Join-Path $PublishDirectory "HIDMAESTRO-USB-THIRD-PARTY-NOTICES.txt")

    $HostExecutable = Join-Path $PublishDirectory "VaporLockControllerHost.exe"
    if (-not (Test-Path -LiteralPath $HostExecutable)) {
        throw "The controller host executable is missing after publish."
    }
    $testOutput = & $HostExecutable --self-test
    if ($LASTEXITCODE -ne 0) {
        throw "The controller host failed its pre-package self-test."
    }
    $testResult = $testOutput | ConvertFrom-Json
    if (!$testResult.signed_usb_transport_verified -or $testResult.windows_signed_packages_verified -ne [bool]$driverRoot -or
        $testResult.signed_usb_ready_protocol -ne 1) {
        throw "The controller host contains different driver resources than requested."
    }
    $testOutput | Write-Output

    $files = @(Get-ChildItem -LiteralPath $PublishDirectory -Recurse -File | ForEach-Object {
        @{
            path = $_.FullName.Substring($PublishDirectory.Length + 1).Replace('\', '/')
            sha256 = (Get-HashText $_.FullName "SHA256").ToLowerInvariant()
        }
    })
    $receipt = @{
        schema_version = 1
        version = $ProductVersion
        driver_signing = "windows-signed"
        signed_usb_ready_protocol = 1
        driver_transport = if ($driverRoot) { "signed-umdf" } else { "signed-usbip" }
        files = $files
    } | ConvertTo-Json -Depth 4
    [IO.File]::WriteAllText((Join-Path $PublishDirectory "CONTROLLER_BUILD.json"), $receipt + [Environment]::NewLine)
    if (Test-Path -LiteralPath $OutputDirectory) {
        if (-not $Clean -or -not (Test-Path -LiteralPath (Join-Path $OutputDirectory "CONTROLLER_BUILD.json"))) {
            throw "The controller builder will only replace a previous verified controller build."
        }
        Remove-GeneratedDirectory $OutputDirectory
    }
    New-Item -ItemType Directory -Path (Split-Path -Parent $OutputDirectory) -Force | Out-Null
    Move-Item -LiteralPath $PublishDirectory -Destination $OutputDirectory
}
finally {
    if (Test-Path -LiteralPath $PublishDirectory) { Remove-GeneratedDirectory $PublishDirectory }
}

Write-Host "Xbox One-compatible controller host is ready at $OutputDirectory"
