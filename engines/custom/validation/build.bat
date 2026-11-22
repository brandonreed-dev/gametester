@echo off
setlocal

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
set "VCVARS="

if exist "%VSWHERE%" (
    for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do (
        if exist "%%i\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%%i\VC\Auxiliary\Build\vcvars64.bat"
    )
)

if not defined VCVARS (
    if exist "%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" (
        set "VCVARS=%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
    )
)

if not defined VCVARS (
    echo error: vcvars64.bat not found. Install the Visual Studio C++ workload.
    exit /b 1
)

call "%VCVARS%" >nul
if errorlevel 1 exit /b 1

set "HERE=%~dp0"
set "SDK=%HERE%.."

if not exist "%HERE%obj" mkdir "%HERE%obj"

cl /nologo /std:c++17 /EHsc /W4 /I"%SDK%" ^
    "%HERE%main.cpp" ^
    "%SDK%\core\GameTesterJson.cpp" ^
    "%SDK%\core\GameTesterProtocol.cpp" ^
    /Fe:"%HERE%custom_validation.exe" /Fo:"%HERE%obj\\"
if errorlevel 1 exit /b 1

"%HERE%custom_validation.exe" %*
