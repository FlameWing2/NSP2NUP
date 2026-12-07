@echo off
rem Crea NSP2NUP.exe (un solo archivo, sin consola) con PyInstaller.
rem Requisitos: Python 3.9+ para Windows (python.org, con "tcl/tk" marcado, viene por defecto).
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller || goto :error
python -m PyInstaller --noconfirm --onefile --windowed --name NSP2NUP nsp2nup.py || goto :error
echo.
echo Listo: dist\NSP2NUP.exe
echo Copia nximport_cli.exe en la misma carpeta que NSP2NUP.exe para que lo encuentre solo.
pause
exit /b 0
:error
echo Fallo la construccion.
pause
exit /b 1
