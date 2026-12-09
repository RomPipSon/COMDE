# ==============================================================================
# FICHIER : utils/periodes.py
# RÔLE    : Calcul unifié des bornes de périodes comptables (Début d'exercice à
#           aujourd'hui, Mois calendaire, Trimestre, Exercice complet, Dates libres)
#           partagé entre la Balance générale et les états d'Analyse Financière.
# ==============================================================================
import calendar
from datetime import date, datetime

import core.session as session

NOMS_MOIS_FR = (
    "Janvier",
    "Février",
    "Mars",
    "Avril",
    "Mai",
    "Juin",
    "Juillet",
    "Août",
    "Septembre",
    "Octobre",
    "Novembre",
    "Décembre",
)

MODES_PERIODE_CYCLE = ("A_CE_JOUR", "MOIS", "TRIMESTRE", "EXERCICE")


def mois_initial_pour_exercice(
    annee: int, date_reference: date | None = None
) -> int:
    """Retourne le mois courant si l'exercice correspond à l'année de référence, sinon 1."""
    ref = date_reference or session.obtenir_date_du_jour()
    return ref.month if ref.year == annee else 1


def trimestre_initial_pour_exercice(
    annee: int, date_reference: date | None = None
) -> int:
    """Retourne le trimestre courant si l'exercice correspond à l'année de référence, sinon 1."""
    ref = date_reference or session.obtenir_date_du_jour()
    return ((ref.month - 1) // 3 + 1) if ref.year == annee else 1


def valider_plage_dates_exercice(
    date_debut: str, date_fin: str, annee: int
) -> tuple[bool, str]:
    """Vérifie le format JJ/MM/AAAA, l'ordre chronologique et l'appartenance à l'exercice."""
    try:
        dt_deb = datetime.strptime((date_debut or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return False, f"Date de début invalide : '{date_debut}' (format JJ/MM/AAAA)."
    try:
        dt_fin = datetime.strptime((date_fin or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return False, f"Date de fin invalide : '{date_fin}' (format JJ/MM/AAAA)."

    if dt_deb.year != annee or dt_fin.year != annee:
        return (
            False,
            f"Les dates doivent appartenir à l'exercice actif ({annee}).",
        )
    if dt_deb > dt_fin:
        return (
            False,
            "La date de début doit être antérieure ou égale à la date de fin.",
        )
    return True, ""


def obtenir_bornes_periode(
    annee: int,
    mode: str = "A_CE_JOUR",
    valeur: int | None = None,
    date_debut_libre: str | None = None,
    date_fin_libre: str | None = None,
    date_reference: date | None = None,
) -> tuple[str, str, str]:
    """Retourne (date_debut, date_fin, libelle_periode) selon le mode choisi."""
    mode_norm = (mode or "A_CE_JOUR").strip().upper()

    if mode_norm == "A_CE_JOUR":
        ref = date_reference or session.obtenir_date_du_jour()
        if ref.year == annee:
            d_fin = ref.strftime("%d/%m/%Y")
            return (f"01/01/{annee}", d_fin, f"Début d'exercice → {d_fin}")
        if ref.year > annee:
            return (
                f"01/01/{annee}",
                f"31/12/{annee}",
                f"Exercice complet {annee} (exercice passé)",
            )
        return (
            f"01/01/{annee}",
            f"31/12/{annee}",
            f"Exercice complet {annee} (exercice futur)",
        )

    if mode_norm == "MOIS":
        mois = int(valeur or 1)
        if not 1 <= mois <= 12:
            raise ValueError(f"Mois invalide : {mois} (attendu 1..12).")
        dernier_jour = calendar.monthrange(annee, mois)[1]
        return (
            f"01/{mois:02d}/{annee}",
            f"{dernier_jour:02d}/{mois:02d}/{annee}",
            f"{NOMS_MOIS_FR[mois - 1]} {annee}",
        )

    if mode_norm == "TRIMESTRE":
        trim = int(valeur or 1)
        if not 1 <= trim <= 4:
            raise ValueError(f"Trimestre invalide : {trim} (attendu 1..4).")
        mois_debut = (trim - 1) * 3 + 1
        mois_fin = mois_debut + 2
        dernier_jour = calendar.monthrange(annee, mois_fin)[1]
        return (
            f"01/{mois_debut:02d}/{annee}",
            f"{dernier_jour:02d}/{mois_fin:02d}/{annee}",
            f"T{trim} {annee} ({NOMS_MOIS_FR[mois_debut - 1]} - {NOMS_MOIS_FR[mois_fin - 1]})",
        )

    if mode_norm == "LIBRE":
        d1 = (date_debut_libre or f"01/01/{annee}").strip()
        d2 = (date_fin_libre or f"31/12/{annee}").strip()
        ok, err = valider_plage_dates_exercice(d1, d2, annee)
        if not ok:
            raise ValueError(err)
        return (d1, d2, f"Période libre ({d1} → {d2})")

    return (f"01/01/{annee}", f"31/12/{annee}", f"Exercice complet {annee}")
