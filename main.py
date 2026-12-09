#!/usr/bin/env python3
import curses
import locale
import os
import subprocess
import sys

from core.verrou import VerrouSession, definir_verrou_actif
from ui.menu import LancementMiseAJourDemandee, menu_principal

if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    verrou = VerrouSession()
    verrou.acquerir_partage()
    definir_verrou_actif(verrou)
    lancer_maj = False
    try:
        curses.wrapper(menu_principal)
    except LancementMiseAJourDemandee:
        lancer_maj = True
    finally:
        definir_verrou_actif(None)
        verrou.liberer()

    if lancer_maj:
        dossier_racine = os.path.dirname(os.path.abspath(__file__))
        script_maj = os.path.join(dossier_racine, "maj.sh")
        res = subprocess.run(["bash", script_maj], cwd=dossier_racine, check=False)
        if res.returncode == 0:
            try:
                rep = input("\nRelancer COMDE maintenant ? [O/n] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                rep = "n"
            if rep in ("", "o", "oui", "y", "yes"):
                os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])
