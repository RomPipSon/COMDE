# ==============================================================================
# FICHIER : ui/banque_ui/banques_menu.py
# RÔLE    : Façade de compatibilité du module UI Banque ré-exportant les 4
#           écrans principaux et les helpers de filtrage/affichage testés.
# ==============================================================================
from ui.banque_ui.comptes_iban_ui import afficher_gestion_comptes_bancaires
from ui.banque_ui.controle_ui import afficher_etat_et_controle_rapprochement
from ui.banque_ui.import_ofx_ui import afficher_import_releve_ofx
from ui.banque_ui.rapprochement_ui import (
    _appliquer_tri_et_filtres_rappro,
    _correspond_recherche_floue,
    afficher_rapprochement_bancaire,
    normaliser_texte,
)
from ui.composants_ui import afficher_message_bas as _afficher_message_bas

__all__ = [
    "afficher_gestion_comptes_bancaires",
    "afficher_import_releve_ofx",
    "afficher_rapprochement_bancaire",
    "afficher_etat_et_controle_rapprochement",
    "_afficher_message_bas",
    "_appliquer_tri_et_filtres_rappro",
    "_correspond_recherche_floue",
    "normaliser_texte",
]
