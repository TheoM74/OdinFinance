import json
import os
import tempfile
import unittest
from unittest import mock

from services import mise_a_jour
from services.mise_a_jour import ARCHIVE, ELEMENTS, URL_ARCHIVES, installer, lire_release, numero, preparer

EMPREINTE = "a" * 64


def reponse(url=URL_ARCHIVES + "v2.3.0/" + ARCHIVE, digest="sha256:" + EMPREINTE):
    return json.dumps({"tag_name": "v2.3.0", "assets": [
        {"name": ARCHIVE, "browser_download_url": url, "digest": digest}]}).encode()


class TestRelease(unittest.TestCase):
    def test_numero(self):
        self.assertGreater(numero("v2.10"), numero("2.9.9"))
        self.assertEqual(numero("v2.2"), numero("2.2.0"))
        with self.assertRaises(ValueError):
            numero("v3.0-beta")

    def test_lire_release(self):
        release = lire_release(reponse())
        self.assertEqual((release.version, release.sha256), ("2.3.0", EMPREINTE))
        self.assertTrue(release.url)
        self.assertIsNone(lire_release(reponse(url="https://exemple.fr/" + ARCHIVE)).url)
        self.assertIsNone(lire_release(reponse(digest=None)).url)
        for invalide in (b"<html>", b"[]", b"{}"):
            with self.assertRaises(ValueError):
                lire_release(invalide)

    def test_archive_alteree_refusee(self):
        with tempfile.TemporaryDirectory() as dossier, self.assertRaises(ValueError):
            preparer(b"altere", EMPREINTE, os.path.join(dossier, "maj"))


class TestInstaller(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.source, self.cible = (os.path.join(dossier.name, nom) for nom in ("source", "cible"))
        for racine, contenu in ((self.source, "neuf"), (self.cible, "vieux")):
            for nom in ELEMENTS:
                os.makedirs(os.path.join(racine, nom))
                self._ecrire(os.path.join(racine, nom, "f"), contenu)
        self._ecrire(os.path.join(self.cible, "bilan.xlsx"), "perso")

    @staticmethod
    def _ecrire(chemin, contenu):
        with open(chemin, "w") as f:
            f.write(contenu)

    def _verifier(self, contenu):
        self.assertEqual(sorted(os.listdir(self.cible)), sorted([*ELEMENTS, "bilan.xlsx"]))
        for nom in ELEMENTS:
            with open(os.path.join(self.cible, nom, "f")) as f:
                self.assertEqual(f.read(), contenu)

    def test_remplace_l_application_et_garde_les_autres_fichiers(self):
        installer(self.source, self.cible)
        self._verifier("neuf")

    def test_echec_remet_l_ancienne_version(self):
        for etape in range(2 * len(ELEMENTS)):
            appels, renommer = [], mise_a_jour._renommer

            def echouer(source, cible):
                appels.append(source)
                if len(appels) == etape + 1:
                    raise PermissionError("verrouillé")
                renommer(source, cible)

            with self.subTest(etape=etape), mock.patch.object(mise_a_jour, "_renommer", echouer):
                with self.assertRaises(PermissionError):
                    installer(self.source, self.cible)
                self._verifier("vieux")
