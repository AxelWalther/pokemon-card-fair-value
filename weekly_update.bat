@echo off
rem Double-click this once a week: new prices, fair values and lists. Safe to start again at any time.
cd /d "%~dp0"
call "%~dp0app\install.bat" || goto problem
echo Weekly update. Keep this window and the laptop open until it says it is finished.
echo.
"%POKEMON_VENV%\Scripts\python" -m src.weekly || goto problem
echo.
echo Finished. Double-click start_dashboard.bat to see the lists.
goto end
:problem
echo.
echo The update did not finish. You can start it again, or copy the text above and ask for help.
:end
pause
