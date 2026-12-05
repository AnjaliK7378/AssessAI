@echo off
cd /d "%~dp0"

if not exist .venv (
    py -3.11 -m venv .venv 2>nul || py -3.10 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate
python -m pip install --upgrade pip >nul
pip install -r requirements.txt

if not exist models\isl_30word\isl_30word.keras (
    echo.
    echo No trained model found. Training now from data\isl ...
    python train.py --dataset data\isl
)

streamlit run app.py
pause
