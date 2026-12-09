# session.py
from datetime import date, datetime
import getpass
import os

# Par défaut, le contexte est initialisé sur l'année système courante (ex: 2026)
_exercice_actif = int(datetime.now().strftime("%Y"))
_utilisateur_actif = (os.environ.get("COMPTA_USER") or getpass.getuser() or "AGENT").strip()
_date_simulee: date | None = None


def obtenir_exercice_actif() -> int:
    """Retourne l'exercice comptable actuellement sélectionné pour la session."""
    global _exercice_actif
    return _exercice_actif


def definir_exercice_actif(annee: int):
    """Bascule le contexte de la session sur une autre année."""
    global _exercice_actif
    _exercice_actif = int(annee)


# Alias conservé pour la rétrocompatibilité des appels existants
définir_exercice_actif = definir_exercice_actif


def obtenir_utilisateur_actif() -> str:
    """Retourne le nom de l'utilisateur/agent actif pour la session courante."""
    global _utilisateur_actif
    return _utilisateur_actif


def definir_utilisateur_actif(nom: str) -> str:
    """Définit le nom de l'utilisateur actif (affiché dans l'en-tête et tracé sur les pièces)."""
    global _utilisateur_actif
    propre = (nom or "").strip()
    if propre:
        _utilisateur_actif = propre[:32]
    return _utilisateur_actif


def obtenir_annee_systeme() -> int:
    """Retourne l'année civile courante (ou l'année de la date simulée en Debug)."""
    return obtenir_date_du_jour().year


def obtenir_date_du_jour() -> date:
    """Retourne la date du jour (ou la date simulée pour la session en mode Debug)."""
    global _date_simulee
    return _date_simulee if _date_simulee is not None else date.today()


def definir_date_simulee(nouvelle_date: date | None) -> date | None:
    """Définit une date système simulée pour la session (None pour revenir à la date réelle)."""
    global _date_simulee
    if nouvelle_date is None:
        _date_simulee = None
    elif isinstance(nouvelle_date, datetime):
        _date_simulee = nouvelle_date.date()
    else:
        _date_simulee = nouvelle_date
    return _date_simulee


def est_date_simulee() -> bool:
    """Retourne True si une date système simulée est active pour la session."""
    return _date_simulee is not None
