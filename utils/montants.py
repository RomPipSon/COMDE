"""Utilitaires de calculs monétaires exacts basés sur Decimal (arrondi comptable au centime)."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

CENTIME = Decimal("0.01")
ZERO_DECIMAL = Decimal("0.00")


def vers_decimal(valeur) -> Decimal:
    """Convertit une valeur numérique ou textuelle en Decimal sans artefact binaire float."""
    if valeur is None or valeur == "":
        return ZERO_DECIMAL
    if isinstance(valeur, Decimal):
        return valeur
    if isinstance(valeur, str):
        texte = valeur.strip().replace(" ", "").replace(",", ".")
        if not texte:
            return ZERO_DECIMAL
        try:
            return Decimal(texte)
        except InvalidOperation as exc:
            raise ValueError(f"Montant invalide : {valeur!r}") from exc
    try:
        return Decimal(str(valeur))
    except InvalidOperation as exc:
        raise ValueError(f"Montant invalide : {valeur!r}") from exc


def arrondir_decimal(valeur) -> Decimal:
    """Arrondit un montant au centime (ROUND_HALF_UP) et élimine le zéro négatif (-0.00)."""
    dec = vers_decimal(valeur).quantize(CENTIME, rounding=ROUND_HALF_UP)
    if dec == ZERO_DECIMAL:
        return ZERO_DECIMAL
    return dec


def arrondir_montant(valeur) -> float:
    """Arrondit un montant au centime via Decimal et renvoie un float propre (sans -0.0)."""
    res = float(arrondir_decimal(valeur))
    return 0.0 if res == 0.0 else res


def sommer_montants_decimal(valeurs: Iterable) -> Decimal:
    """Somme exacte en Decimal d'une séquence de montants, arrondie au centime."""
    total = ZERO_DECIMAL
    for v in valeurs:
        if v is not None and v != "":
            total += vers_decimal(v)
    return arrondir_decimal(total)


def sommer_montants(valeurs: Iterable) -> float:
    """Somme exacte en Decimal d'une séquence de montants, retournée en float propre."""
    res = float(sommer_montants_decimal(valeurs))
    return 0.0 if res == 0.0 else res


def ecart_montants(a, b) -> float:
    """Calcule la différence exacte (a - b) en Decimal, arrondie au centime."""
    res = float(arrondir_decimal(vers_decimal(a) - vers_decimal(b)))
    return 0.0 if res == 0.0 else res


def sont_equilibres(total_debit, total_credit) -> bool:
    """Retourne True si Débit et Crédit sont strictement égaux au centime près."""
    return arrondir_decimal(total_debit) == arrondir_decimal(total_credit)
