@echo off
rem One-time install: Python environment, packages, voice model files, language model.
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating the Python environment...
  py -3.11 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 ( echo Python 3.11 was not found. Install it from python.org and run this again. & pause & exit /b 1 )
) else ( echo [1/4] Python environment already exists. )

echo [2/4] Installing packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 ( echo Package install failed. & pause & exit /b 1 )

echo [3/4] Voice model files (Kokoro, about 340 MB)...
if not exist "data\models" mkdir "data\models"
set KOKORO=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
if not exist "data\models\kokoro-v1.0.onnx" curl -L --fail -o "data\models\kokoro-v1.0.onnx" %KOKORO%/kokoro-v1.0.onnx
if not exist "data\models\voices-v1.0.bin" curl -L --fail -o "data\models\voices-v1.0.bin" %KOKORO%/voices-v1.0.bin

echo [4/4] Language model...
where ollama >nul 2>&1
if errorlevel 1 (
  echo Ollama is not installed. Get it from https://ollama.com, then run:  ollama pull gemma4:12b
) else (
  ollama list | findstr /c:"gemma4:12b" >nul || ollama pull gemma4:12b
)

echo [extra] Camera mirror-mode models (MediaPipe, Apache-2.0, about 31 MB)...
set MP=ui\vendor\mediapipe
if not exist "%MP%\wasm" mkdir "%MP%\wasm"
if not exist "%MP%\pose_landmarker_full.task" curl -L --fail -o "%MP%\pose_landmarker_full.task" https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_full/float16/latest/pose_landmarker_full.task
if not exist "%MP%\hand_landmarker.task" curl -L --fail -o "%MP%\hand_landmarker.task" https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task
if not exist "%MP%\vision_bundle.mjs" (
  curl -L --fail -o "%TEMP%\orion-tasks-vision.tgz" https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-1.2.3.tgz
  if not exist "%TEMP%\orion-tasks-vision" mkdir "%TEMP%\orion-tasks-vision"
  tar -xzf "%TEMP%\orion-tasks-vision.tgz" -C "%TEMP%\orion-tasks-vision"
  copy /y "%TEMP%\orion-tasks-vision\package\vision_bundle.mjs" "%MP%\" >nul
  copy /y "%TEMP%\orion-tasks-vision\package\wasm\vision_wasm_module_internal.js" "%MP%\wasm\" >nul
  copy /y "%TEMP%\orion-tasks-vision\package\wasm\vision_wasm_module_internal.wasm" "%MP%\wasm\" >nul
)

if not exist ".env" (
  copy /y ".env.example" ".env" >nul
  echo Created .env from .env.example. Put your Brave Search API key after BRAVE_API_KEY= to enable web search and the client finder.
)
echo.
echo Done. Start ORION with start_orion.bat
pause
