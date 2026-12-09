"""Module dédié aux traitements et contrôles automatiques à l'ouverture de la comptabilité.

Architecture extensible par registre : chaque contrôle/tâche retourne soit None (rien à signaler),
soit un dictionnaire descriptif standardisé présenté à l'utilisateur pour confirmation.
"""

from datetime import date

import core.bdd as bdd
import core.session as session
from modules.comptabilite.abonnements_data import (
    comptabiliser_echeances_echues,
    lister_echeances_echues,
    synchroniser_echeances_exercice,
)
from utils.montants import sommer_montants


def analyser_abonnements_echus(
    annee: int, date_reference: date | None = None
) -> dict | None:
    """Synchronise les trames d'abonnements de l'exercice et détecte les échéances arrivées à terme."""
    if bdd.exercice_est_cloture(annee):
        return None

    synchroniser_echeances_exercice(annee)
    echues = lister_echeances_echues(annee, date_reference=date_reference)
    if not echues:
        return None

    total = sommer_montants(e["montant"] for e in echues)
    return {
        "code": "ABONNEMENTS_ECHUS",
        "titre": "ÉCHÉANCES D'ABONNEMENTS ARRIVÉES À TERME",
        "resume": (
            f"{len(echues)} échéance(s) échue(s) sur {annee} "
            f"(Total : {total:.2f} EUR)"
        ),
        "question": "Voulez-vous comptabiliser ces échéances au journal maintenant ?",
        "nb_elements": len(echues),
        "total_montant": total,
        "elements": echues,
        "executer": lambda: comptabiliser_echeances_echues(
            annee, date_reference=date_reference
        ),
    }


# Registre des analyses automatiques exécutées à l'ouverture.
# Pour ajouter de futurs contrôles comptables automatisés, il suffit d'ajouter une fonction ici.
REGISTRE_ANALYSES_OUVERTURE = [
    analyser_abonnements_echus,
]


def analyser_taches_ouverture(
    annee: int | None = None, date_reference: date | None = None
) -> list[dict]:
    """Exécute tous les contrôles/traitements déclarés et retourne ceux qui nécessitent une action."""
    ex_cible = int(annee if annee is not None else session.obtenir_exercice_actif())
    taches = []
    for analyse_fn in REGISTRE_ANALYSES_OUVERTURE:
        resultat = analyse_fn(ex_cible, date_reference=date_reference)
        if resultat is not None:
            taches.append(resultat)
    return taches
