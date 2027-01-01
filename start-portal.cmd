@echo off
rem Start the VoIP Operations Portal with the built-in SIP lab and mock HA pair.
rem Extra arguments are passed through to `python -m portal.run` (for example
rem --token or --port). Use --no-lab to skip the lab.
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %ERRORLEVEL%==0 (
  set "PY=py -3"
) else (
  set "PY=python"
)

%PY% -m portal.run --start-lab --start-ha-mocks --find-port --open %*

endlocal
