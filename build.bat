@echo off
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
where py >nul 2>nul || (echo Install Python 3.12 x64 first & pause & exit /b 1)
py -3.12 -m venv .venv || goto fail
call .venv\Scripts\activate.bat
python check_project.py || goto fail
python -m pip install -r requirements.txt || goto fail
python -c "import webview, PIL.ImageGrab; print('Native window and capture imports OK')" || goto fail
python -m pip install numpy scipy pytest || goto fail
python -m pip check || goto fail
python build_ci.py test || goto fail
python build_ci.py build || goto fail
python build_ci.py smoke || goto fail
echo dist\LocalAgent.exe
pause
exit /b 0
:fail
echo Build failed
pause
exit /b 1
