# ==============================================================================
# FICHIER : modules/analyse/compte_resultat_data.py
# RÔLE    : Façade métier du Compte de Résultat (classes 6 & 7).
#           Délègue le calcul XML au moteur générique `moteur_etats.py`.
# ==============================================================================
import os

import core.session as session
from modules.analyse.moteur_etats import executer_etat_financier

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_COMPTE_RESULTAT_PATH = os.path.join(
    BASE_DIR, "config", "analyse_compte_resultat.xml"
)


def calculer_compte_resultat(
    annee: int | None = None,
    date_debut: str | None = None,
    date_fin: str | None = None,
    chemin_xml: str | None = None,
    mouvements: list[dict] | None = None,
) -> dict:
    """Calcule le Compte de Résultat pour l'exercice et la période demandés."""
    ex_cible = annee if annee is not None else session.obtenir_exercice_actif()
    xml_path = chemin_xml or CONFIG_COMPTE_RESULTAT_PATH
    return executer_etat_financier(
        chemin_xml=xml_path,
        annee=ex_cible,
        date_debut=date_debut,
        date_fin=date_fin,
        mouvements=mouvements,
    )
