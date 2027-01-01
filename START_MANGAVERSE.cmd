@echo off
rem Double-click to start MangaVerse AI. The first start sets everything up (it asks first).
rem "Bypass" counts for this one window only; no Windows setting is changed.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0RUN_MANGAVERSE.ps1" %*
if errorlevel 1 pause
