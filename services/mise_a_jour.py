"""Mise à jour de l'application compilée depuis les Releases GitHub (sans Qt).

Un programme ne peut pas remplacer ses propres fichiers sous Windows. La nouvelle version est donc extraite dans un
dossier temporaire, puis lancée avec `ARG_INSTALLER` : elle attend la fermeture de l'ancienne, prend sa place et la
relance. Une nouvelle version incapable de démarrer ne remplace ainsi jamais celle qui fonctionne.
Seuls les fichiers de l'application sont remplacés : la base et les réglages sont dans le dossier de l'utilisateur.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass

DEPOT = "TheoM74/OdinFinance"
URL_API = f"https://api.github.com/repos/{DEPOT}/releases/latest"
URL_PAGE = f"https://github.com/{DEPOT}/releases/latest"
URL_ARCHIVES = f"https://github.com/{DEPOT}/releases/download/"

# L'ancienne version lance la nouvelle avec cet argument, suivi du dossier à mettre à jour et de son PID :
# ne pas le changer, les versions déjà installées ne pourraient plus se mettre à jour.
ARG_INSTALLER = "--installer-mise-a-jour"
ARG_TERMINEE = "--mise-a-jour-terminee"
DELAI_FERMETURE = 60  # secondes

# Nom de l'archive (build.yml), dossier de l'application dans l'archive, éléments à remplacer, exécutable.
# _internal passe en premier : sous Windows il est verrouillé tant que l'ancienne version tourne.
if sys.platform == "win32":
    ARCHIVE, RACINE, ELEMENTS = "OdinFinance-Windows.zip", "OdinFinance", ("_internal", "OdinFinance.exe")
    EXECUTABLE = "OdinFinance.exe"
elif sys.platform == "darwin":
    ARCHIVE, RACINE, ELEMENTS = "OdinFinance-macOS.zip", "", ("OdinFinance.app",)
    EXECUTABLE = os.path.join("OdinFinance.app", "Contents", "MacOS", "OdinFinance")
else:
    ARCHIVE, RACINE, ELEMENTS = "OdinFinance-Linux.tar.gz", "OdinFinance", ("_internal", "OdinFinance")
    EXECUTABLE = "OdinFinance"


@dataclass(frozen=True)
class Release:
    version: str
    url: str | None  # None si l'archive de ce système manque ou n'a pas d'empreinte : pas d'installation automatique
    sha256: str


def numero(version: str) -> tuple[int, ...]:
    """« v2.10 » -> (2, 10, 0), comparable à un autre numéro. ValueError si le format est inconnu."""
    trouve = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", version)
    if not trouve:
        raise ValueError(f"numéro de version inconnu : {version}")
    return tuple(int(n or 0) for n in trouve.groups())


def lire_release(contenu: bytes) -> Release:
    """Lit la réponse de l'API GitHub. ValueError si elle n'a pas la forme attendue."""
    try:
        donnees = json.loads(contenu)
        version = ".".join(map(str, numero(donnees["tag_name"])))
        archive = next((a for a in donnees["assets"] if a["name"] == ARCHIVE), {})
        url, empreinte = archive.get("browser_download_url") or "", archive.get("digest") or ""
        valide = url.startswith(URL_ARCHIVES) and re.fullmatch(r"sha256:[0-9a-f]{64}", empreinte)
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError("réponse de GitHub inattendue") from e
    return Release(version, url if valide else None, empreinte.removeprefix("sha256:"))


def dossier_installation() -> str | None:
    """Dossier qui contient les éléments de l'application en cours. None si elle ne peut pas se remplacer : lancée
    depuis les sources, renommée, ou dans un dossier en lecture seule."""
    if not getattr(sys, "frozen", False):
        return None
    executable = os.path.realpath(sys.executable)
    dossier = executable.removesuffix(os.sep + EXECUTABLE)
    if dossier == executable or not all(os.path.exists(os.path.join(dossier, nom)) for nom in ELEMENTS):
        return None
    try:
        with tempfile.TemporaryFile(dir=dossier):
            return dossier
    except OSError:
        return None


def preparer(archive: bytes, sha256: str, dossier: str) -> str:
    """Vérifie l'archive et l'extrait dans `dossier` (vidé avant). Renvoie le dossier de la nouvelle application."""
    if hashlib.sha256(archive).hexdigest() != sha256:
        raise ValueError("le fichier téléchargé est incomplet ou altéré")
    shutil.rmtree(dossier, ignore_errors=True)
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, ARCHIVE)
    with open(chemin, "wb") as f:
        f.write(archive)
    if sys.platform == "darwin":  # zipfile perdrait les liens symboliques et les droits d'exécution du .app
        subprocess.run(["/usr/bin/ditto", "-x", "-k", chemin, dossier], check=True)
    elif chemin.endswith(".zip"):
        with zipfile.ZipFile(chemin) as z:
            z.extractall(dossier)
    else:
        with tarfile.open(chemin) as t:
            t.extractall(dossier, filter="data")
    os.remove(chemin)
    racine = os.path.join(dossier, RACINE)
    if not os.path.isfile(os.path.join(racine, EXECUTABLE)):
        raise ValueError("l'archive ne contient pas l'application")
    return racine


def lancer(dossier: str, *arguments: str):
    """Lance l'application de `dossier`, indépendante du processus en cours."""
    # Le répertoire courant ne doit pas être le dossier à remplacer : Windows le verrouillerait.
    subprocess.Popen([os.path.join(dossier, EXECUTABLE), *arguments], cwd=os.path.expanduser("~"),
                     env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, start_new_session=True)


def attendre_fermeture(pid: int):
    """Attend la fin de l'ancienne version, qui a lancé ce processus. Sous Windows, _renommer s'en charge."""
    limite = time.monotonic() + DELAI_FERMETURE
    while sys.platform != "win32" and os.getppid() == pid:
        if time.monotonic() > limite:
            raise TimeoutError("l'ancienne version est toujours ouverte")
        time.sleep(0.1)


def installer(source: str, cible: str):
    """Remplace les éléments de l'application de `cible` par ceux de `source`, sans toucher aux autres fichiers.
    En cas d'échec, l'ancienne version est remise en place et l'erreur est relancée."""
    chemins = [os.path.join(cible, nom) for nom in ELEMENTS]
    remplaces = []
    try:
        for nom, chemin in zip(ELEMENTS, chemins):
            _supprimer(chemin + ".nouveau")
            _supprimer(chemin + ".ancien")
            _copier(os.path.join(source, nom), chemin + ".nouveau")
        for chemin in chemins:
            _renommer(chemin, chemin + ".ancien")
            remplaces.append(chemin)
            _renommer(chemin + ".nouveau", chemin)
    except OSError:
        for chemin in reversed(remplaces):
            _supprimer(chemin)
            _renommer(chemin + ".ancien", chemin)
        for chemin in chemins:
            _supprimer(chemin + ".nouveau")
        raise
    for chemin in chemins:
        _supprimer(chemin + ".ancien")


def _copier(source: str, cible: str):
    if os.path.isdir(source):
        shutil.copytree(source, cible, symlinks=True)
    else:
        shutil.copy2(source, cible)


def _supprimer(chemin: str):
    if os.path.isdir(chemin):
        shutil.rmtree(chemin, ignore_errors=True)
    elif os.path.exists(chemin):
        try:
            os.remove(chemin)
        except OSError:
            pass  # un reste encore verrouillé sera supprimé à la mise à jour suivante


def _renommer(source: str, cible: str):
    """Sous Windows, le renommage est refusé tant que l'ancienne version (ou un antivirus) utilise les fichiers."""
    limite = time.monotonic() + DELAI_FERMETURE
    while True:
        try:
            os.rename(source, cible)
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() > limite:
                raise
            time.sleep(0.2)
