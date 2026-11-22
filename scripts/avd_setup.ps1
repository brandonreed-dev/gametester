#Requires -Version 5.1
<#
.SYNOPSIS
    Bootstraps a rooted, NoEmulator-masked Android Virtual Device for GameTester.

.DESCRIPTION
    Installs the required SDK packages, creates a Pixel 8 / API 36 AVD with the resource
    profile Unreal documents for emulator testing (>= 4 GB RAM, storage >= 2x the game),
    applies the graphics feature flags, and prints the manual KernelSU/NoEmulator checklist
    that cannot be automated from the host.

    NoEmulator is a KernelSU module (GPL-3.0). It is never bundled with GameTester; this
    script only verifies that it is installed and configured.

.PARAMETER Launch
    Start the emulator with a gRPC endpoint after provisioning.

.EXAMPLE
    pwsh scripts/avd_setup.ps1 -AvdName GameTester_Pixel8_API36 -Launch

.NOTES
    Requires: Android SDK command-line tools, JDK 17+, Windows Hypervisor Platform enabled.
    Verified constraints: x86_64 only for NoEmulator; API 35+ for arm64 (Unreal docs).
#>
[CmdletBinding()]
param(
    [string]$AvdName    = 'GameTester_Pixel8_API36',
    [int]   $ApiLevel   = 36,
    [ValidateSet('x86_64', 'arm64-v8a')]
    [string]$Abi        = 'x86_64',
    [int]   $RamMb      = 4096,
    [int]   $Cores      = 4,
    [int]   $StorageMb  = 8192,
    [string]$Device     = 'pixel_8',
    [int]   $GrpcPort   = 8554,
    [string]$SdkRoot    = $env:ANDROID_SDK_ROOT,
    [string]$DataRoot   = $(if ($env:GAMETESTER_DATA_ROOT) { $env:GAMETESTER_DATA_ROOT } else { 'H:\GameTester' }),
    [int]   $MinFreeGb  = 10,
    [switch]$SkipPackages,
    [switch]$Launch
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:Failures = [System.Collections.Generic.List[string]]::new()

function Write-Step  { param([string]$m) Write-Host "`n==> $m" -ForegroundColor Cyan }
function Write-Ok    { param([string]$m) Write-Host "  [ok] $m" -ForegroundColor Green }
function Write-Warn2 { param([string]$m) Write-Host "  [!!] $m" -ForegroundColor Yellow }
function Write-Fail  { param([string]$m) Write-Host "  [xx] $m" -ForegroundColor Red; $script:Failures.Add($m) }

# --------------------------------------------------------------------------------------
# 0. Preconditions
# --------------------------------------------------------------------------------------
Write-Step 'Checking host prerequisites'

if (-not $SdkRoot) {
    foreach ($candidate in @(
        "$env:LOCALAPPDATA\Android\Sdk",
        "$env:USERPROFILE\AppData\Local\Android\Sdk",
        'C:\Android\Sdk'
    )) {
        if (Test-Path $candidate) { $SdkRoot = $candidate; break }
    }
}

if (-not $SdkRoot -or -not (Test-Path $SdkRoot)) {
    throw "Android SDK not found. Install the command-line tools and set ANDROID_SDK_ROOT. " +
          "Expected one of: %LOCALAPPDATA%\Android\Sdk, C:\Android\Sdk."
}
Write-Ok "SDK root: $SdkRoot"

$sdkManager  = Join-Path $SdkRoot 'cmdline-tools\latest\bin\sdkmanager.bat'
$avdManager  = Join-Path $SdkRoot 'cmdline-tools\latest\bin\avdmanager.bat'
$emulatorExe = Join-Path $SdkRoot 'emulator\emulator.exe'
$adbExe      = Join-Path $SdkRoot 'platform-tools\adb.exe'

foreach ($tool in @($sdkManager, $avdManager)) {
    if (-not (Test-Path $tool)) { throw "Missing $tool. Install 'cmdline-tools;latest' into $SdkRoot." }
}
Write-Ok 'sdkmanager and avdmanager present'

if ($DataRoot) {
    $rootDrive = (Split-Path -Qualifier $DataRoot).TrimEnd(':')
    $drive = Get-PSDrive -Name $rootDrive -ErrorAction SilentlyContinue
    if ($drive) {
        $freeGb = [math]::Round($drive.Free / 1GB, 1)
        if ($freeGb -lt $MinFreeGb) {
            Write-Fail "Data root drive $rootDrive has $freeGb GB free; need >= $MinFreeGb GB."
        } else {
            Write-Ok "Data root drive $rootDrive has $freeGb GB free"
        }
    } else {
        Write-Warn2 "Data root drive not found: $DataRoot (will be created on first run)"
    }
}

if ($Abi -ne 'x86_64') {
    Write-Warn2 'NoEmulator requires x86_64. An arm64 AVD will not pass the masking check.'
}

# --------------------------------------------------------------------------------------
# 1. SDK packages
# --------------------------------------------------------------------------------------
if (-not $SkipPackages) {
    Write-Step 'Installing SDK packages (this may take a while)'

    $systemImage = "system-images;android$ApiLevel;google_apis;$Abi"
    $packages = @(
        'platform-tools',
        "platforms;android$ApiLevel",
        $systemImage,
        'emulator',
        "build-tools;$ApiLevel.0.0"
    )

    $yes = (1..20 | ForEach-Object { 'y' }) -join "`n"
    $yes | & $sdkManager --licenses | Out-Null
    foreach ($pkg in $packages) {
        Write-Host "  installing $pkg"
        & $sdkManager $pkg
        if ($LASTEXITCODE -ne 0) { Write-Fail "Failed to install $pkg" }
    }
} else {
    Write-Warn2 'Skipping package installation (-SkipPackages)'
}

# --------------------------------------------------------------------------------------
# 2. create or update the AVD
# --------------------------------------------------------------------------------------
Write-Step "Provisioning AVD '$AvdName'"

$systemImage = "system-images;android$ApiLevel;google_apis;$Abi"
$existing = (& $avdManager list avd) -join "`n"

if ($existing -match [regex]::Escape("Name: $AvdName")) {
    Write-Ok "AVD already exists; updating configuration"
} else {
    'no' | & $avdManager create avd --name $AvdName --package $systemImage --device $Device --force
    if ($LASTEXITCODE -ne 0) { throw "avdmanager failed to create $AvdName" }
    Write-Ok "AVD created"
}

$avdHome = [Environment]::GetEnvironmentVariable('ANDROID_AVD_HOME')
if (-not $avdHome) { $avdHome = Join-Path $env:USERPROFILE '.android\avd' }
$avdDir  = Join-Path $avdHome "$AvdName.avd"
$cfgPath = Join-Path $avdDir 'config.ini'

if (-not (Test-Path $cfgPath)) { throw "config.ini not found at $cfgPath" }

function Set-IniValue {
    param([string]$Path, [string]$Key, [string]$Value)
    $lines = if (Test-Path $Path) { Get-Content -LiteralPath $Path } else { @() }
    $found = $false
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=") {
            $found = $true
            "$Key=$Value"
        } else { $line }
    }
    if (-not $found) { $out = @($out) + "$Key=$Value" }
    Set-Content -LiteralPath $Path -Value $out -Encoding ascii
}

if ($RamMb -lt 4096) {
    Write-Warn2 'RAM below 4096 MB: Unreal may not run, and 3D games will stutter.'
}
$ramSetting = $RamMb

Set-IniValue $cfgPath 'hw.ramSize'              $ramSetting
Set-IniValue $cfgPath 'hw.cpu.ncore'            $Cores
Set-IniValue $cfgPath 'disk.dataPartition.size' "${StorageMb}M"
Set-IniValue $cfgPath 'hw.gpu.enabled'          'yes'
Set-IniValue $cfgPath 'hw.gpu.mode'             'swiftshader_indirect'   # keep the GPU for inference
Set-IniValue $cfgPath 'hw.keyboard'             'yes'
Set-IniValue $cfgPath 'hw.audioInput'           'no'
Set-IniValue $cfgPath 'showDeviceFrame'         'no'
Write-Ok "config.ini: ram=${ramSetting}MB cores=$Cores storage=${StorageMb}MB gpu=swiftshader_indirect"

# --------------------------------------------------------------------------------------
# 3. graphics feature flags (documented for Unreal emulator testing)
# --------------------------------------------------------------------------------------
$androidDir  = Join-Path $env:USERPROFILE '.android'
$featuresIni = Join-Path $androidDir 'AndroidFeatures.ini'
if (-not (Test-Path $androidDir)) { New-Item -ItemType Directory -Path $androidDir | Out-Null }

Set-IniValue $featuresIni 'Vulkan'      'on'
Set-IniValue $featuresIni 'GLDirectMem' 'on'
Write-Ok "AndroidFeatures.ini: Vulkan=on, GLDirectMem=on"

# --------------------------------------------------------------------------------------
# 4. manual steps that cannot be automated from the host
# --------------------------------------------------------------------------------------
Write-Step 'Manual steps (required once per AVD)'
@'
  1. Boot the AVD and enable Developer options + USB debugging.

  2. Root it:
       - Install KernelSU-Next (manager app + patched boot image for this image).
       - Install susfs4ksu-lkm-x64 (>= 0.0.8) and confirm it loads.
       - NoEmulator refuses to install without it.

  3. Install NoEmulator:
       - KernelSU manager -> Modules -> Install from storage -> noemulator.zip
       - Reboot. Open NoEmulator -> Options; choose the phone to claim.
       - It is GPL-3.0 and is NOT bundled with GameTester.

  4. Verify masking:
       - Run your emulator-detector app. Required result: zero clear signals.
       - Any leaked signal is listed in the NoEmulator log; fix before running tests.

  5. Seed the device identity (locale, apps, gallery, contacts):
       testerd device seed --avd "<AVD name>" --persona casual_35yo

  6. Run the smoke gate:
       testerd doctor --target avd_x86_64 --engine unity
'@ | Write-Host

if ($Abi -ne 'x86_64') {
    Write-Warn2 'This AVD is not x86_64. NoEmulator will not install; use it only as a fallback target.'
}

# gRPC authentication: -grpc-use-token. The emulator creates and manages the token in its own
# home directory; the host reads it from the same place. We do not invent a token file here.

# --------------------------------------------------------------------------------------
# 5. optional launch
# --------------------------------------------------------------------------------------
if ($Launch) {
    Write-Step "Launching emulator with gRPC on port $GrpcPort"
    if (-not (Test-Path $emulatorExe)) { throw "emulator.exe not found at $emulatorExe" }

    $emuArgs = @(
        '-avd', $AvdName,
        '-grpc', $GrpcPort,
        '-grpc-use-token',
        '-no-boot-anim',
        '-no-audio',
        '-no-snapshot-save'
    )
    Start-Process -FilePath $emulatorExe -ArgumentList $emuArgs | Out-Null

    if (Test-Path $adbExe) {
        & $adbExe wait-for-device | Out-Null
        $booted = $false
        for ($i = 0; $i -lt 120; $i++) {
            $state = (& $adbExe shell getprop sys.boot_completed 2>$null | Out-String).Trim()
            if ($state -eq '1') { $booted = $true; break }
            Start-Sleep -Seconds 2
        }
        if ($booted) { Write-Ok 'Device booted' } else { Write-Fail 'Device did not report boot_completed within 4 minutes' }
        & $adbExe devices
    } else {
        Write-Warn2 "adb not found at $adbExe; skipping boot wait"
    }
}

# --------------------------------------------------------------------------------------
# 6. summary
# --------------------------------------------------------------------------------------
Write-Step 'Summary'
Write-Host "  AVD        : $AvdName"
Write-Host "  Device     : $Device"
Write-Host "  Image      : $systemImage"
Write-Host "  RAM/cores  : ${ramSetting} MB / $Cores"
Write-Host "  Storage    : ${StorageMb} MB"
Write-Host "  gRPC port  : $GrpcPort"
Write-Host "  gRPC auth  : -grpc-use-token (token managed by the emulator)"
Write-Host "  Data root  : $DataRoot"
Write-Host "  AVD dir    : $avdDir"

if ($script:Failures.Count -gt 0) {
    Write-Host "`nCompleted with $($script:Failures.Count) problem(s):" -ForegroundColor Red
    $script:Failures | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
    exit 1
}

Write-Host "`nProvisioning complete. Manual steps above must be done before the first test run." -ForegroundColor Green
