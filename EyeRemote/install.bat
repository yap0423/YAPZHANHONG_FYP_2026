@echo off
echo ============================================================
echo  EyeRemote - Installation Script
echo ============================================================
echo.

echo [1/4] Installing EyeTrax from local source...
pip install -e "..\Downloads\EyeTrax-extracted\EyeTrax-master"
if errorlevel 1 (
    echo Trying PyPI instead...
    pip install eyetrax
)

echo.
echo [2/4] Installing core dependencies...
pip install customtkinter Pillow pyautogui pynput screeninfo numpy^<2

echo.
echo [3/4] Installing face recognition (dlib + face_recognition)...
pip install dlib
if errorlevel 1 (
    echo.
    echo WARNING: dlib install failed.
    echo Try:  pip install cmake  then  pip install dlib
    echo Or:   conda install -c conda-forge dlib
    echo EyeRemote will fall back to OpenCV-based face detection.
    echo.
)
pip install face_recognition

echo.
echo [4/4] Done!
echo.
echo To run EyeRemote:   python main.py
echo.
pause
