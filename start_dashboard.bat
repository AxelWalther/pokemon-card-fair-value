@echo off
rem Double-click to open the dashboard. The first start installs what it needs (a few minutes).
cd /d "%~dp0"
call "%~dp0app\install.bat" || goto problem
echo The dashboard opens in your browser. Close this window to stop it.
"%POKEMON_VENV%\Scripts\python" -m streamlit run app/dashboard.py
goto end
:problem
echo Something went wrong. Please copy the text above.
:end
pause
