@echo off
setlocal
if "%~1"=="" exit /b 2
if "%~2"=="" exit /b 2
call "%~1" %~2 >nul || exit /b 1
pushd "%~dp0"
if not exist %~2 mkdir %~2
cl /nologo /utf-8 /std:c++17 /EHsc /MT /O2 /DUNICODE /D_UNICODE /LD quick_tip.cpp /Fo:%~2\quick_tip.obj /link /def:quick_tip.def /implib:%~2\quick_tip.lib /out:%~2\quick_tip_v17.dll ole32.lib oleaut32.lib uuid.lib user32.lib gdi32.lib advapi32.lib runtimeobject.lib oleacc.lib
set build_result=%errorlevel%
popd
exit /b %build_result%
