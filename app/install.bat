@echo off
rem Used by start_dashboard.bat and weekly_update.bat. Installs the packages once, and again when
rem requirements.txt changes. They go outside OneDrive, so they are not uploaded.
if "%POKEMON_VENV%"=="" set "POKEMON_VENV=%LOCALAPPDATA%\PokemonDashboard"
if not exist "%POKEMON_VENV%\installed.txt" goto install
fc /b requirements.txt "%POKEMON_VENV%\installed.txt" >nul && exit /b 0
:install
echo Installing, please wait a few minutes...
if not exist "%POKEMON_VENV%\Scripts\python.exe" py -3 -m venv "%POKEMON_VENV%" || exit /b 1
"%POKEMON_VENV%\Scripts\python" -m pip install --quiet --disable-pip-version-check -r requirements.txt || exit /b 1
copy /y requirements.txt "%POKEMON_VENV%\installed.txt" >nul
exit /b 0
