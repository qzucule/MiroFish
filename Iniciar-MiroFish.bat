@echo off
chcp 65001 >nul
title MiroFish Standalone
cd /d "%~dp0"

rem --- Encontrar o Python (3.10 ou superior) ---
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo.
  echo  O Python nao foi encontrado.
  echo  Instale o Python 3.10+ em https://www.python.org/downloads/ ^(marque "Add python.exe to PATH"^)
  echo  ou descarregue o executavel MiroFish-Standalone.exe na pagina de Releases do repositorio.
  echo.
  pause
  exit /b 1
)

rem --- Ambiente virtual na primeira execucao ---
if not exist ".venv\Scripts\python.exe" (
  echo A preparar o ambiente pela primeira vez ^(1-2 minutos^)...
  %PY% -m venv .venv || goto :erro
  ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :erro
)

".venv\Scripts\python.exe" -m mirofish serve
goto :eof

:erro
echo.
echo  Ocorreu um erro ao preparar o ambiente. Verifique a ligacao a internet e tente de novo.
pause
exit /b 1
