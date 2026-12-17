"""Copies de sauvegarde de la base, dans un dossier choisi par l'utilisateur (de préférence un dossier
synchronisé : OneDrive, Google Drive, Dropbox…) pour que les données survivent à une panne du PC."""
import glob
import os
import sqlite3
from contextlib import closing
from datetime import datetime

PREFIXE = "OdinFinance-"
COPIES_GARDEES = 20


def lister(dossier: str) -> list[str]:
    """Copies présentes dans `dossier`, la plus récente d'abord (l'horodatage du nom se trie comme la date)."""
    return sorted(glob.glob(os.path.join(glob.escape(dossier), f"{PREFIXE}*.db")), reverse=True)


def sauvegarder(chemin_base: str, dossier: str, garder: int = COPIES_GARDEES, maintenant: datetime | None = None) -> str:
    """Copie la base dans `dossier` et ne garde que les `garder` copies les plus récentes. Renvoie le chemin créé.

    L'API backup de SQLite donne une copie cohérente même si la base est ouverte ; la copie est écrite sous un nom
    temporaire puis renommée, pour que le service de synchronisation n'envoie jamais un fichier à moitié écrit."""
    os.makedirs(dossier, exist_ok=True)
    cible = os.path.join(dossier, f"{PREFIXE}{maintenant or datetime.now():%Y%m%d-%H%M%S}.db")
    temporaire = cible + ".tmp"
    with closing(sqlite3.connect(chemin_base)) as source, closing(sqlite3.connect(temporaire)) as copie:
        source.backup(copie)
    os.replace(temporaire, cible)
    for ancienne in lister(dossier)[garder:]:
        os.remove(ancienne)
    return cible


def date_copie(chemin: str) -> datetime | None:
    try:
        return datetime.strptime(os.path.basename(chemin)[len(PREFIXE):-3], "%Y%m%d-%H%M%S")
    except ValueError:
        return None
