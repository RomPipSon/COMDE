# ==============================================================================
# FICHIER : modules/analyse/financement_data.py
# RÔLE    : Façade métier du Tableau de financement (Flux de trésorerie).
#           Délègue le calcul XML au moteur générique `moteur_etats.py`.
# ==============================================================================
import os

import core.session as session
from modules.analyse.moteur_etats import executer_etat_financier
from utils.periodes import NOMS_MOIS_FR, obtenir_bornes_periode

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_FINANCEMENT_PATH = os.path.join(
    BASE_DIR, "config", "analyse_financement_et_budget.xml"
)


def calculer_tableau_financement(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str | None = None,
    mouvements: list[dict] | None = None,
) -> dict:
    """Calcule le Tableau de financement (Flux de trésorerie) pour l'exercice et la période."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    xml_path = chemin_xml or CONFIG_FINANCEMENT_PATH
    return executer_etat_financier(
        chemin_xml=xml_path,
        annee=ex_cible,
        date_debut=date_debut,
        date_fin=date_fin,
        mouvements=mouvements,
    )
