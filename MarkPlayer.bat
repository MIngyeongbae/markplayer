@echo off
rem Start MarkPlayer. You can also drop a video file onto this file.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0run.py" %*
