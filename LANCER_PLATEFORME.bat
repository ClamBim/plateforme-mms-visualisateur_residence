@echo off
chcp 65001 >nul
title Plateforme MMS — Demarrage

:: ============================================================
::  LANCER_PLATEFORME.bat
::  Plateforme MMS — Visualisation immersive + Floutage IA + Navigation
::  Autrice : EL FADILI Amal
::
::  Double-cliquez sur ce fichier pour :
::    1. Installer automatiquement les dépendances (premiere fois seulement)
::    2. Demarrer automatiquement le serveur IA
::    3. Ouvrir la plateforme dans votre navigateur
:: ============================================================

cd /d "%~dp0"

echo.
echo ============================================================
echo    Plateforme MMS - Visualisation + Floutage IA + Navigation
echo ============================================================
echo.

:: ── 1. Verifier que Python est disponible ────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERREUR] Python n'est pas installe ou n'est pas dans le PATH.
    echo.
    echo  Installez Python 3.10+ depuis https://www.python.org
    echo  Cochez "Add Python to PATH" lors de l'installation.
    echo.
    pause
    exit /b 1
)

for /f "tokens=*" %%v in ('python --version 2^>^&1') do echo [OK] %%v detecte.
echo.

:: ── 2. Verifier et installer les dependances automatiquement ──
echo [INFO] Verification des dependances Python...
python -c "import flask, flask_cors, ultralytics, cv2, PIL, numpy, scipy, shapely, ezdxf" >nul 2>&1

if errorlevel 1 (
    echo.
    echo ============================================================
    echo   PREMIERE UTILISATION - Installation des dependances
    echo   (cette etape ne se fait qu'une seule fois)
    echo ============================================================
    echo.
    echo [INFO] Installation en cours... (peut prendre 3-5 minutes)
    echo        Ne fermez pas cette fenetre.
    echo.

    if not exist "requirements_blur.txt" (
        echo [ERREUR] requirements_blur.txt introuvable dans :
        echo          %CD%
        pause
        exit /b 1
    )

    python -m pip install -r requirements_blur.txt
    if errorlevel 1 (
        echo.
        echo [ERREUR] L'installation a echoue.
        echo  Essayez manuellement :
        echo    pip install -r requirements_blur.txt
        pause
        exit /b 1
    )

    echo.
    echo [OK] Toutes les dependances ont ete installees avec succes !
    echo.
) else (
    echo [OK] Toutes les dependances sont deja installees.
    echo.
)

:: ── 3. Verifier si le serveur tourne deja sur le port 5000 ───
netstat -ano 2>nul | findstr ":5000 " | findstr "LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Serveur deja actif sur le port 5000.
    goto OPEN_BROWSER
)

:: ── 4. Verifier que server.py existe ─────────────────────────
if not exist "server.py" (
    echo [ERREUR] Fichier server.py introuvable dans :
    echo          %CD%
    echo.
    pause
    exit /b 1
)

:: ── 5. Demarrer le serveur Flask (fenetre minimisee) ──────────
echo [INFO] Demarrage du serveur IA (floutage + navigation)...
echo.
start "Serveur MMS (ne pas fermer)" /min python server.py

:: ── 6. Attendre que le serveur soit pret (max 90 secondes) ────
echo [INFO] Chargement du modele YOLO en cours...
echo        (premiere fois : peut prendre 30-40 secondes)
echo.

set /a TRIES=0
set /a MAX_TRIES=45

:WAIT_LOOP
set /a TRIES+=1

if %TRIES% gtr %MAX_TRIES% (
    echo.
    echo [ATTENTION] Le serveur prend plus de temps que prevu.
    echo             Verifiez la fenetre "Serveur MMS" pour les details.
    goto OPEN_BROWSER
)

echo     Essai %TRIES% / %MAX_TRIES% - Connexion au serveur...

ping -n 3 127.0.0.1 >nul 2>&1

powershell -Command "try { Invoke-WebRequest -Uri 'http://localhost:5000/health' -TimeoutSec 2 -UseBasicParsing | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1

if errorlevel 1 goto WAIT_LOOP

echo.
echo [OK] Serveur pret !

:: ── 7. Ouvrir le navigateur ───────────────────────────────────
:OPEN_BROWSER
echo.
echo [INFO] Ouverture de la plateforme dans le navigateur...
start "" "http://localhost:5000/"

echo.
echo ============================================================
echo.
echo   La plateforme est accessible sur :
echo.
echo     http://localhost:5000/
echo.
echo   La fenetre "Serveur MMS (ne pas fermer)" doit
echo   rester minimisee pendant votre session.
echo.
echo   Pour arreter : fermez la fenetre "Serveur MMS".
echo.
echo ============================================================
echo.

timeout /t 8 /nobreak >nul
exit /b 0
