@echo off
setlocal
call "%~1" %2 >nul || exit /b 1
pushd "%~dp0"
cl /nologo /utf-8 /std:c++17 /EHsc /MT /O2 /LD quick_caret.cpp /Fo:%2\quick_caret.obj /link /out:%2\quick_caret_v2.dll user32.lib ole32.lib oleacc.lib oleaut32.lib uuid.lib
exit /b %errorlevel%
