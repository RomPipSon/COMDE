import io
import os
import sys
import unittest
from datetime import datetime

# Ajout de la racine du projet au PYTHONPATH pour permettre les imports
RACINE_PROJET = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE_PROJET not in sys.path:
    sys.path.insert(0, RACINE_PROJET)

FICHIER_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "rapport_tests.log"
)

# Codes couleurs ANSI pour le terminal
VERT_GRAS = "\033[1;32m"
ROUGE_GRAS = "\033[1;31m"
CYAN_GRAS = "\033[1;36m"
RESET = "\033[0m"


class DoubleSortie:
    """Écrit en couleur dans le terminal et en texte brut dans le tampon du fichier log."""

    def __init__(self, flux_console, flux_fichier):
        self.flux_console = flux_console
        self.flux_fichier = flux_fichier

    def _coloriser(self, texte: str) -> str:
        """Applique une coloration ANSI lisible sur les statuts unittest."""
        if texte.strip() == "ok":
            return texte.replace("ok", f"{VERT_GRAS}OK{RESET}")
        if texte.startswith("OK"):
            return f"{VERT_GRAS}{texte}{RESET}"
        if texte.strip() in ("FAIL", "ERROR") or texte.startswith(
            ("FAIL:", "ERROR:", "FAILED")
        ):
            return f"{ROUGE_GRAS}{texte}{RESET}"
        return texte

    def write(self, texte):
        self.flux_console.write(self._coloriser(texte))
        self.flux_fichier.write(texte)

    def flush(self):
        self.flux_console.flush()
        self.flux_fichier.flush()


def executer_et_logger():
    """Lance tous les tests de non-régression et génère tests/rapport_tests.log."""
    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    tampon_log = io.StringIO()
    sortie_double = DoubleSortie(sys.stdout, tampon_log)

    separateur = (
        "======================================================================\n"
    )
    titre = f"RAPPORT DE TESTS DE NON-RÉGRESSION - {horodatage}\n"

    sys.stdout.write(f"{CYAN_GRAS}{separateur}{titre}{separateur}{RESET}")
    tampon_log.write(f"{separateur}{titre}{separateur}")

    # Découverte et exécution de tous les fichiers test_*.py du dossier tests/
    dossier_tests = os.path.dirname(os.path.abspath(__file__))
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=dossier_tests, pattern="test_*.py")

    runner = unittest.TextTestRunner(stream=sortie_double, verbosity=2)
    resultat = runner.run(suite)

    # Écriture du rapport brut sur disque
    with open(FICHIER_LOG, "w", encoding="utf-8") as f:
        f.write(tampon_log.getvalue())

    print(f"\n📄 Rapport complet enregistré dans : {FICHIER_LOG}")
    return 0 if resultat.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(executer_et_logger())
