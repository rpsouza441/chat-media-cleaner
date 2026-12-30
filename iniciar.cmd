@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto deps
py -3.12 -m venv .venv || goto fail
:deps
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import PIL, numpy, pillow_heif, onnxruntime, tokenizers, huggingface_hub" 2>nul && goto run
"%PY%" -m pip install -r requirements.txt
:run
"%PY%" app_web.py
pause
exit /b
:fail
echo Instale Python 3.12 x64 com o launcher py e tente novamente.
pause
