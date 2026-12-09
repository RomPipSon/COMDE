import curses
from datetime import datetime

import core.session as session
from core.bdd import exercice_est_cloture
from modules.comptabilite.journal_data import (
    basculer_type_operation_ouverture,
    chercher_libelle_compte,
    creer_operation_vide,
    enregistrer_commentaire_operation,
    enregistrer_mouvements_operation,
    mettre_a_jour_entete_operation,
    obtenir_commentaire_operation,
    obtenir_entete_operation,
    obtenir_mouvements_operation,
    obtenir_operations_condensees,
    obtenir_prochain_num_piece_exercice,
    obtenir_types_operations,
    supprimer_operation_et_mouvements,
)
from modules.tiers.tiers_data import (
    obtenir_details_tiers,
    obtenir_echeances_operation,
)
from ui.composants_ui import (
    safe_addstr,
    saisir_cellule_grille as _saisir_cellule_grille,
    saisir_date_intelligente,
    saisir_texte_utf8,
    selectionner_compte_depuis_plan,
)
from ui.comptabilite_ui.grand_livre import afficher_grand_livre
from ui.comptabilite_ui.journal_popups import (
    choisir_et_valider_tiers_mouvement_popup as _choisir_et_valider_tiers_mouvement_popup,
    demander_echeance_tiers_popup as _demander_echeance_tiers_popup,
    demander_moyen_paiement_popup as _demander_moyen_paiement_popup,
    demander_tiers_mouvement_popup as _demander_tiers_mouvement_popup,
    formulaire_popup_commentaire,
    formulaire_popup_tri_journal,
    selectionner_compte_habituel_tiers_popup as _selectionner_compte_habituel_tiers_popup,
)
from ui.comptabilite_ui.journal_view import (
    rafraichir_detail_bas_statique,
    rafraichir_liste_haut,
)
from utils.filtre_moteur import (
    evaluer_plage_date,
    evaluer_plage_numerique,
    formulaire_popup_filtrage_avance,
    match_flou,
)
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    arrondir_montant,
    ecart_montants,
    sommer_montants_decimal,
    sont_equilibres,
)

# Variable persistante pour mémoriser le filtre dans la session du journal
CRITERES_FILTRE_ACTIFS = None


def calculer_equilibre_grille(lignes_grille) -> tuple[float, float, float, bool]:
    """Calcule (total_debit, total_credit, solde, est_equilibre) en Decimal exact."""
    tot_deb_dec = sommer_montants_decimal(l[1] for l in lignes_grille if l[1])
    tot_cred_dec = sommer_montants_decimal(l[2] for l in lignes_grille if l[2])
    solde = ecart_montants(tot_deb_dec, tot_cred_dec)
    return (
        arrondir_montant(tot_deb_dec),
        arrondir_montant(tot_cred_dec),
        solde,
        sont_equilibres(tot_deb_dec, tot_cred_dec),
    )


def determiner_colonne_apres_compte(lignes_grille, focus_ligne: int) -> int:
    """Choisit la colonne cible (1=Débit, 2=Crédit) après validation d'un compte.

    Si la ligne a déjà un montant, conserve son côté ; sinon oriente vers la colonne
    qui permet d'équilibrer l'écart existant (Débit par défaut si nul/équilibré).
    """
    if 0 <= focus_ligne < len(lignes_grille):
        deb_ligne = arrondir_decimal(lignes_grille[focus_ligne][1] or 0)
        cred_ligne = arrondir_decimal(lignes_grille[focus_ligne][2] or 0)
        if deb_ligne > ZERO_DECIMAL and cred_ligne == ZERO_DECIMAL:
            return 1
        if cred_ligne > ZERO_DECIMAL and deb_ligne == ZERO_DECIMAL:
            return 2

    _, _, solde, _ = calculer_equilibre_grille(lignes_grille)
    if solde > 0:
        return 2
    return 1


def calculer_suggestion_montant(lignes_grille, focus_ligne: int, focus_col: int) -> str:
    """Retourne la valeur initiale proposée à l'édition d'une cellule Débit (1) ou Crédit (2).

    - Si la cellule contient déjà un montant > 0, renvoie ce montant pour faciliter la retouche.
    - Sinon, propose le montant exact d'équilibre si la colonne correspond au côté manquant.
    """
    if not (0 <= focus_ligne < len(lignes_grille)) or focus_col not in (1, 2):
        return ""

    val_existante = arrondir_decimal(lignes_grille[focus_ligne][focus_col] or 0)
    if val_existante > ZERO_DECIMAL:
        return f"{val_existante:.2f}"

    deb_autres = sommer_montants_decimal(
        l[1] for i, l in enumerate(lignes_grille) if i != focus_ligne and l[1]
    )
    cred_autres = sommer_montants_decimal(
        l[2] for i, l in enumerate(lignes_grille) if i != focus_ligne and l[2]
    )
    solde_autres = arrondir_decimal(deb_autres - cred_autres)
    if focus_col == 1 and solde_autres < ZERO_DECIMAL:
        return f"{abs(solde_autres):.2f}"
    if focus_col == 2 and solde_autres > ZERO_DECIMAL:
        return f"{solde_autres:.2f}"
    return ""


def appliquer_saisie_montant_et_avancer(
    lignes_grille, focus_ligne: int, focus_col: int, mnt: float
) -> tuple[int, int, bool]:
    """Enregistre le montant saisi sur la ligne active et calcule la prochaine position.

    - Débit == 0 : passe simplement en colonne Crédit sur la même ligne.
    - Débit > 0 ou Crédit > 0 : la ligne est terminée.
      * S'il existe déjà une ligne en dessous -> descend sur celle-ci (colonne Compte).
      * Si on est sur la dernière ligne et que l'écriture n'est pas équilibrée ->
        crée automatiquement une nouvelle ligne vide et place le curseur dessus.
      * Si l'écriture est équilibrée -> ne crée pas de nouvelle ligne (touche [A] disponible).
    """
    if focus_col == 1:
        lignes_grille[focus_ligne][1] = mnt
        if mnt > 0:
            lignes_grille[focus_ligne][2] = 0.0
        else:
            return focus_ligne, 2, False
    else:
        lignes_grille[focus_ligne][2] = mnt
        if mnt > 0:
            lignes_grille[focus_ligne][1] = 0.0
        elif float(lignes_grille[focus_ligne][1] or 0.0) <= 0.0:
            return focus_ligne, 0, False

    _, _, _, est_equilibre = calculer_equilibre_grille(lignes_grille)

    if focus_ligne < len(lignes_grille) - 1:
        return focus_ligne + 1, 0, False

    if not est_equilibre:
        lignes_grille.append(["", 0.0, 0.0, "", None])
        return len(lignes_grille) - 1, 0, True

    return focus_ligne, 0, False


def supprimer_ligne_grille(lignes_grille, focus_ligne: int) -> tuple[int, int, bool]:
    """Supprime la ligne sélectionnée dans la grille (ou la réinitialise s'il n'en reste qu'une)."""
    if focus_ligne < 0 or focus_ligne >= len(lignes_grille):
        return focus_ligne, 0, False

    if len(lignes_grille) > 1:
        lignes_grille.pop(focus_ligne)
        return min(focus_ligne, len(lignes_grille) - 1), 0, True

    lignes_grille[0] = ["", 0.0, 0.0, "", None]
    return 0, 0, True


def moteur_masque_saisie_kilometre(
    win_bas,
    stdscr,
    draw_header_fn,
    id_op_cible,
    h,
    w,
    num_piece_affiche=None,
    est_creation=False,
    lignes_initiales=None,
    provenance="JOURNAL",
):
    """Masque de saisie unifié (En-tête Date/Libellé + Grille d'écritures dans un seul écran)."""
    ex_actif = session.obtenir_exercice_actif()
    id_op_initial = id_op_cible

    if lignes_initiales:
        lignes_grille = [list(l) for l in lignes_initiales]
    elif id_op_cible is not None:
        lignes_grille = obtenir_mouvements_operation(id_op_cible)
    else:
        lignes_grille = []

    if num_piece_affiche is not None:
        num_titre = num_piece_affiche
    elif id_op_cible is not None:
        num_titre = id_op_cible
    else:
        num_titre = obtenir_prochain_num_piece_exercice(ex_actif)

    if not lignes_grille:
        lignes_grille.append(["", 0.0, 0.0, "", None])

    entete = obtenir_entete_operation(id_op_cible) if id_op_cible is not None else None
    date_op_aff = entete["date_op"] if entete else ""
    lib_op_aff = entete["libelle"] if entete else ""
    commentaire_en_attente = None
    tiers_pre_choisis_lignes: dict[int, dict] = {}

    # Focus initial :
    # - Si en-tête incomplet (création neuve) -> sur la Date (focus_ligne = -1, focus_col = 0)
    # - Sinon (modification ou création pré-remplie depuis la Banque) -> sur la 1re ligne vide de la grille
    if not date_op_aff or not lib_op_aff:
        focus_ligne = -1
        focus_col = 0 if not date_op_aff else 1
    else:
        idx_vide = next(
            (i for i, l in enumerate(lignes_grille) if not str(l[0]).strip()), 0
        )
        focus_ligne = idx_vide
        focus_col = 0
    scroll_offset_grille = 0

    while True:
        win_bas.clear()
        win_bas.box()
        titre_box = (
            f" NOUVELLE ÉCRITURE : PIÈCE N°{num_titre} "
            if (est_creation and id_op_cible is None)
            else f" MODE ÉDITION EN GRILLE : PIÈCE N°{num_titre} "
        )
        win_bas.addstr(
            0,
            2,
            titre_box,
            curses.color_pair(4) | curses.A_BOLD,
        )

        h_win, w_win = win_bas.getmaxyx()

        # --- Mise en page adaptative : garantit au moins 4 lignes visibles en permanence ---
        if h_win >= 17:
            y_entete = 2
            y_entete_cols = 4
            y_start_grille = 6
            pas_ligne = 2
        else:
            y_entete = 1
            y_entete_cols = 3
            y_start_grille = 4
            pas_ligne = 1

        # --- Ligne d'en-tête navigable (focus_ligne == -1) ---
        x_date = 12
        x_lib = 39
        larg_lib = max(15, min(50, w_win - x_lib - 3))
        str_date = f"{date_op_aff:<10}"[:10]
        str_lib = f"{lib_op_aff:<{larg_lib}}"[:larg_lib]

        win_bas.addstr(y_entete, 5, "Date : ", curses.color_pair(3) | curses.A_BOLD)
        attr_date = (
            curses.color_pair(2) | curses.A_BOLD
            if (focus_ligne == -1 and focus_col == 0)
            else (curses.color_pair(1) | curses.A_BOLD if date_op_aff else curses.A_DIM)
        )
        win_bas.addstr(
            y_entete, x_date, str_date if date_op_aff else "JJ/MM/AAAA", attr_date
        )

        win_bas.addstr(
            y_entete, 25, "|  Libellé : ", curses.color_pair(3) | curses.A_BOLD
        )
        attr_lib = (
            curses.color_pair(2) | curses.A_BOLD
            if (focus_ligne == -1 and focus_col == 1)
            else (curses.color_pair(1) | curses.A_BOLD if lib_op_aff else curses.A_DIM)
        )
        placeholder_lib = "(Saisir libellé)".ljust(larg_lib)[:larg_lib]
        win_bas.addstr(
            y_entete, x_lib, str_lib if lib_op_aff else placeholder_lib, attr_lib
        )

        win_bas.addstr(
            y_entete_cols,
            5,
            "COMPTE   | LIBELLÉ DU COMPTE                 | DÉBIT      | CRÉDIT",
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        hauteur_dispo = max(1, (h_win - 3) - y_start_grille)
        max_lignes_visibles = max(1, (hauteur_dispo + pas_ligne - 1) // pas_ligne)

        if focus_ligne >= 0:
            if focus_ligne < scroll_offset_grille:
                scroll_offset_grille = focus_ligne
            elif focus_ligne >= scroll_offset_grille + max_lignes_visibles:
                scroll_offset_grille = focus_ligne - max_lignes_visibles + 1

        y_grid = y_start_grille
        fin_fenetre = min(
            scroll_offset_grille + max_lignes_visibles, len(lignes_grille)
        )
        for idx in range(scroll_offset_grille, fin_fenetre):
            if y_grid >= h_win - 2:
                break
            ligne_actuelle = lignes_grille[idx]
            cpt_v, deb_v, cred_v, lib_v, _ = ligne_actuelle
            t_pre_l = tiers_pre_choisis_lignes.get(idx)
            lib_aff = (
                f"{lib_v} [{t_pre_l['nom']}]"
                if (t_pre_l and t_pre_l.get("compte") == str(cpt_v).strip())
                else lib_v
            )

            str_cpt = f"{cpt_v:<5}"
            str_deb = f"{f'{deb_v:.2f}' if deb_v > 0 else '':<10}"
            str_crd = f"{f'{cred_v:.2f}' if cred_v > 0 else '':<10}"

            if idx == focus_ligne:
                win_bas.addstr(y_grid, 3, ">", curses.color_pair(2) | curses.A_BOLD)
                win_bas.addstr(
                    y_grid,
                    5,
                    str_cpt,
                    (curses.color_pair(2) | curses.A_BOLD)
                    if focus_col == 0
                    else (curses.color_pair(1) | curses.A_BOLD),
                )
                win_bas.addstr(y_grid, 14, "| ")
                win_bas.addstr(y_grid, 16, f"{lib_aff[:33]:<33}", curses.color_pair(3))
                win_bas.addstr(y_grid, 50, "| ")
                win_bas.addstr(
                    y_grid,
                    52,
                    str_deb,
                    (curses.color_pair(2) | curses.A_BOLD)
                    if focus_col == 1
                    else (curses.color_pair(1) | curses.A_BOLD),
                )
                win_bas.addstr(y_grid, 63, "| ")
                win_bas.addstr(
                    y_grid,
                    65,
                    str_crd,
                    (curses.color_pair(2) | curses.A_BOLD)
                    if focus_col == 2
                    else (curses.color_pair(1) | curses.A_BOLD),
                )
            else:
                win_bas.addstr(y_grid, 5, str_cpt, curses.color_pair(1))
                win_bas.addstr(y_grid, 14, "| ", curses.color_pair(1))
                win_bas.addstr(y_grid, 16, f"{lib_aff[:33]:<33}", curses.color_pair(1))
                win_bas.addstr(y_grid, 50, "| ", curses.color_pair(1))
                win_bas.addstr(y_grid, 52, f"{str_deb:<10}", curses.color_pair(1))
                win_bas.addstr(y_grid, 63, "| ", curses.color_pair(1))
                win_bas.addstr(y_grid, 65, f"{str_crd:<10}", curses.color_pair(1))
            y_grid += pas_ligne

        tot_deb, tot_cred, solde, est_equilibre = calculer_equilibre_grille(
            lignes_grille
        )
        prefixe_tot = (
            f"TOTAUX -> Débit: {tot_deb:.2f} | Crédit: {tot_cred:.2f} | "
        )
        safe_addstr(
            win_bas,
            h_win - 2,
            5,
            prefixe_tot[: max(1, w_win - 7)],
            curses.color_pair(4) | curses.A_BOLD,
        )
        x_statut = 5 + len(prefixe_tot)
        if x_statut < w_win - 2:
            if est_equilibre and tot_deb > 0:
                txt_eq = " ÉQUILIBRÉ — [V] Sauver "
                attr_eq = curses.color_pair(2) | curses.A_BOLD
            elif est_equilibre:
                txt_eq = "ÉQUILIBRÉ"
                attr_eq = curses.color_pair(4) | curses.A_BOLD
            else:
                txt_eq = f" ÉCART : {solde:+.2f} "
                attr_eq = curses.color_pair(5) | curses.A_BOLD
            safe_addstr(
                win_bas,
                h_win - 2,
                x_statut,
                txt_eq[: max(1, w_win - x_statut - 2)],
                attr_eq,
            )

        barre_aide = (
            " [↑/↓/←/→] Navig  [TAB] Suiv  [ENTRÉE] Édit  [T] Tiers→Cpt  "
            "[A] +Lig  [S] -Lig  [C] Note  [V] Sauver  [Q/ÉCHAP] Annul"
        )
        safe_addstr(
            stdscr,
            h - 2,
            2,
            barre_aide[: max(1, w - 3)],
            curses.A_DIM,
        )

        if focus_ligne == -1:
            win_bas.move(y_entete, x_date if focus_col == 0 else x_lib)
        else:
            ligne_ecran_curseur = (
                y_start_grille + (focus_ligne - scroll_offset_grille) * pas_ligne
            )
            if focus_col == 0:
                win_bas.move(ligne_ecran_curseur, 5)
            elif focus_col == 1:
                win_bas.move(ligne_ecran_curseur, 52)
            elif focus_col == 2:
                win_bas.move(ligne_ecran_curseur, 65)

        win_bas.refresh()
        stdscr.refresh()
        key = stdscr.getch()

        if key in (ord("q"), ord("Q"), 27):
            if est_creation and id_op_cible is not None:
                supprimer_operation_et_mouvements(id_op_cible, historiser=False)
            break

        elif key == curses.KEY_UP:
            if focus_ligne > 0:
                focus_ligne -= 1
            elif focus_ligne == 0:
                focus_ligne = -1
                focus_col = 0
        elif key == curses.KEY_DOWN:
            if focus_ligne == -1:
                focus_ligne = 0
                focus_col = 0
            elif focus_ligne < len(lignes_grille) - 1:
                focus_ligne += 1
        elif key == curses.KEY_LEFT:
            if focus_ligne == -1:
                focus_col = (focus_col - 1) % 2
            else:
                focus_col = (focus_col - 1) % 3
        elif key == curses.KEY_RIGHT or key == 9:
            if focus_ligne == -1:
                if focus_col == 0:
                    focus_col = 1
                elif key == 9:
                    focus_ligne = 0
                    focus_col = 0
                else:
                    focus_col = 0
            else:
                focus_col = (focus_col + 1) % 3

        elif key in (ord("c"), ord("C")):
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! ACTIONS SÉCURISÉES : L'exercice est clôturé !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            if commentaire_en_attente is not None:
                c_init = commentaire_en_attente["commentaire"]
                i_init = commentaire_en_attente["est_important"]
            elif id_op_cible is not None:
                infos_comm = obtenir_commentaire_operation(id_op_cible)
                c_init = infos_comm["commentaire"] if infos_comm else ""
                i_init = infos_comm["est_important"] if infos_comm else False
            else:
                c_init, i_init = "", False

            res_comm = formulaire_popup_commentaire(
                stdscr, draw_header_fn, c_init, i_init
            )

            if res_comm is not None:
                if id_op_cible is not None:
                    enregistrer_commentaire_operation(
                        id_op_cible, res_comm["commentaire"], res_comm["est_important"]
                    )
                else:
                    commentaire_en_attente = res_comm

            stdscr.touchwin()
            stdscr.refresh()
            win_bas.touchwin()
            win_bas.refresh()
            continue

        elif key in (ord("a"), ord("A")):
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! MODIFICATION REFUSÉE : L'exercice est clôturé !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            lignes_grille.append(["", 0.0, 0.0, "", None])
            focus_ligne = len(lignes_grille) - 1
            focus_col = 0
            continue

        elif key in (ord("s"), ord("S"), curses.KEY_DC):
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! MODIFICATION REFUSÉE : L'exercice est clôturé !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            if focus_ligne >= 0:
                idx_suppr = focus_ligne
                focus_ligne, focus_col, _ = supprimer_ligne_grille(
                    lignes_grille, focus_ligne
                )
                # Réindexer tiers_pre_choisis_lignes après suppression
                nouveaux_pre = {}
                for k_i, v_t in tiers_pre_choisis_lignes.items():
                    if k_i < idx_suppr:
                        nouveaux_pre[k_i] = v_t
                    elif k_i > idx_suppr:
                        nouveaux_pre[k_i - 1] = v_t
                tiers_pre_choisis_lignes = nouveaux_pre
            continue

        elif key in (ord("t"), ord("T")) and focus_ligne >= 0:
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! MODIFICATION REFUSÉE : L'exercice est clôturé !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            from modules.tiers.tiers_suivi_data import (
                lister_comptes_habituels_partenaire,
                lister_suggestions_tiers_pour_libelle,
            )

            sugg_lib = lister_suggestions_tiers_pour_libelle(lib_op_aff, annee=ex_actif)
            res_t_guide = _demander_tiers_mouvement_popup(
                stdscr,
                suggestions=sugg_lib,
                titre_popup=" SAISIE GUIDÉE PAR TIERS (TIERS → COMPTE) ",
                autoriser_creation=False,
                autoriser_aucun=False,
                titre_section_prioritaire="── Suggérés pour ce libellé ──",
                inclure_divers=False,
            )
            if res_t_guide and res_t_guide.get("id_partenaire") is not None:
                cpts_hab = lister_comptes_habituels_partenaire(
                    res_t_guide["id_partenaire"], annee=ex_actif
                )
                if not cpts_hab:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    safe_addstr(
                        stdscr,
                        h - 1,
                        2,
                        f"!! « {res_t_guide['nom']} » n'a pas encore de compte habituel : saisissez le compte avec [ENTRÉE]. !!",
                        curses.A_REVERSE | curses.A_BOLD,
                    )
                    stdscr.refresh()
                    stdscr.getch()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    stdscr.touchwin()
                    stdscr.refresh()
                    win_bas.touchwin()
                    win_bas.refresh()
                    continue

                cpt_choisi = _selectionner_compte_habituel_tiers_popup(
                    stdscr, res_t_guide["nom"], cpts_hab
                )
                if cpt_choisi is not None:
                    code_c = cpt_choisi["id_compte"]
                    lib_c = cpt_choisi["libelle_compte"] or chercher_libelle_compte(code_c)
                    lignes_grille[focus_ligne][0] = code_c
                    lignes_grille[focus_ligne][3] = lib_c
                    tiers_pre_choisis_lignes[focus_ligne] = {
                        "id_partenaire": res_t_guide["id_partenaire"],
                        "nom": res_t_guide["nom"],
                        "compte": code_c,
                    }
                    # Ciblage intelligent sur la colonne d'équilibre (Débit / Crédit)
                    td, tc, _, _ = calculer_equilibre_grille(lignes_grille)
                    ecart_eq = ecart_montants(td, tc)
                    if ecart_eq > 0 and lignes_grille[focus_ligne][1] == 0 and lignes_grille[focus_ligne][2] == 0:
                        lignes_grille[focus_ligne][2] = ecart_eq
                        focus_col = 2
                    elif ecart_eq < 0 and lignes_grille[focus_ligne][1] == 0 and lignes_grille[focus_ligne][2] == 0:
                        lignes_grille[focus_ligne][1] = abs(ecart_eq)
                        focus_col = 1
                    else:
                        focus_col = 2 if code_c.startswith("7") else 1
            stdscr.touchwin()
            stdscr.refresh()
            win_bas.touchwin()
            win_bas.refresh()
            continue

        elif key in (ord("v"), ord("V")):
            from modules.comptabilite.journal_data import (
                compte_est_bancaire_recense,
                obtenir_moyens_paiement_operation,
                definir_moyen_paiement_mouvement,
            )

            # 1. Validation de l'en-tête (Date & Libellé)
            try:
                dt_verif = datetime.strptime(date_op_aff.strip(), "%d/%m/%Y")
                if dt_verif.year != ex_actif:
                    raise ValueError(
                        f"DATE HORS EXERCICE : La date {date_op_aff} ne correspond pas à l'exercice {ex_actif}."
                    )
            except ValueError as err_dt:
                msg_dt = (
                    str(err_dt)
                    if "HORS EXERCICE" in str(err_dt)
                    else "Veuillez saisir une date valide (JJ/MM/AAAA) avant de sauvegarder."
                )
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1, 2, f"!! {msg_dt} !!", curses.A_REVERSE | curses.A_BOLD
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                focus_ligne, focus_col = -1, 0
                continue

            lib_propre = " ".join(lib_op_aff.split())
            if not lib_propre:
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! Veuillez saisir un libellé de transaction avant de sauvegarder. !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                focus_ligne, focus_col = -1, 1
                continue

            # 2. Création ou mise à jour de l'en-tête
            cree_a_l_instant = False
            if id_op_cible is None:
                ok_crea, msg_crea, new_id = creer_operation_vide(
                    ex_actif, date_op_aff.strip(), lib_propre
                )
                if not ok_crea:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    stdscr.addstr(
                        h - 1, 2, f"!! {msg_crea} !!", curses.A_REVERSE | curses.A_BOLD
                    )
                    stdscr.refresh()
                    stdscr.getch()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    continue
                id_op_cible = new_id
                cree_a_l_instant = True
            else:
                ok_ent, msg_ent = mettre_a_jour_entete_operation(
                    id_op_cible, date_op_aff.strip(), lib_propre
                )
                if not ok_ent:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    stdscr.addstr(
                        h - 1, 2, f"!! {msg_ent} !!", curses.A_REVERSE | curses.A_BOLD
                    )
                    stdscr.refresh()
                    stdscr.getch()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    continue

            from modules.tiers.tiers_suivi_data import (
                compte_eligible_suivi_tiers,
                definir_partenaire_mouvement,
                lister_suggestions_tiers_pour_compte,
                obtenir_partenaires_operation,
            )

            anciens_moyens_par_compte: dict[str, list[str]] = {}
            anciens_partenaires_par_compte: dict[str, list[dict]] = {}
            anciennes_echeances_par_compte: dict[str, list[str]] = {}
            if not est_creation:
                anciens_mvts = obtenir_mouvements_operation(id_op_cible)
                anciens_mp = obtenir_moyens_paiement_operation(id_op_cible)
                anciens_part = obtenir_partenaires_operation(id_op_cible)
                anciennes_ech = obtenir_echeances_operation(id_op_cible)
                for am in anciens_mvts:
                    cpt_am = str(am[0]).strip()
                    mp_exist = anciens_mp.get(am[4])
                    if mp_exist:
                        anciens_moyens_par_compte.setdefault(cpt_am, []).append(mp_exist)
                    part_exist = anciens_part.get(am[4])
                    if part_exist:
                        anciens_partenaires_par_compte.setdefault(cpt_am, []).append(
                            {
                                "id_partenaire": part_exist["id_partenaire"],
                                "nom": str(part_exist.get("nom") or ""),
                            }
                        )
                    ech_exist = anciennes_ech.get(am[4])
                    if ech_exist:
                        anciennes_echeances_par_compte.setdefault(cpt_am, []).append(
                            ech_exist
                        )

            ok_save, msg_save = enregistrer_mouvements_operation(
                id_op_cible, lignes_grille
            )
            if not ok_save:
                if cree_a_l_instant:
                    supprimer_operation_et_mouvements(id_op_cible, historiser=False)
                    id_op_cible = id_op_initial
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                safe_addstr(
                    stdscr,
                    h - 1,
                    2,
                    f" {msg_save} "[: max(10, w - 4)],
                    curses.color_pair(5) | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            if commentaire_en_attente is not None:
                enregistrer_commentaire_operation(
                    id_op_cible,
                    commentaire_en_attente["commentaire"],
                    commentaire_en_attente["est_important"],
                )

            # Enrichissement ligne par ligne des mouvements enregistrés :
            # pour chaque ligne, moyen de paiement (banque), puis tiers suivi (cl. 4/6/7)
            # et immédiatement date d'échéance (cl. 4 rattachée à un tiers).
            mvts_enregistres = obtenir_mouvements_operation(id_op_cible)
            tiers_pre_par_compte: dict[str, list[dict]] = {}
            for idx_lg, lg in enumerate(lignes_grille):
                cpt_lg = str(lg[0]).strip()
                t_lg = tiers_pre_choisis_lignes.get(idx_lg)
                if (
                    t_lg
                    and t_lg.get("compte") == cpt_lg
                    and (float(lg[1] or 0.0) > 0 or float(lg[2] or 0.0) > 0)
                ):
                    tiers_pre_par_compte.setdefault(cpt_lg, []).append(t_lg)

            nb_suivi_tiers_total = sum(
                1
                for m in mvts_enregistres
                if (float(m[1] or 0.0) > 0 or float(m[2] or 0.0) > 0)
                and compte_eligible_suivi_tiers(str(m[0]).strip())
            )
            idx_st = 0
            dernier_tiers_choisi: dict | None = None
            tiers_applique_tous: dict | None = None

            for m_e in mvts_enregistres:
                cpt_e = str(m_e[0]).strip()
                deb_e = float(m_e[1] or 0.0)
                cred_e = float(m_e[2] or 0.0)
                lib_e = str(m_e[3] or "")
                id_mvt_e = int(m_e[4])
                if deb_e <= 0 and cred_e <= 0:
                    continue

                sens_e = "Débit" if deb_e > 0 else "Crédit"
                montant_e = deb_e if deb_e > 0 else cred_e

                # 1. Moyen de paiement (comptes bancaires recensés)
                if compte_est_bancaire_recense(cpt_e):
                    liste_prec = anciens_moyens_par_compte.get(cpt_e, [])
                    moyen_prec = liste_prec.pop(0) if liste_prec else None

                    moyen_choisi = _demander_moyen_paiement_popup(
                        stdscr,
                        cpt_e,
                        lib_e,
                        montant_e,
                        sens_e,
                        moyen_initial=moyen_prec,
                    )
                    if moyen_choisi is not None:
                        definir_moyen_paiement_mouvement(id_mvt_e, moyen_choisi)
                    elif moyen_prec:
                        definir_moyen_paiement_mouvement(id_mvt_e, moyen_prec)

                # 2. Suivi des tiers / partenaire (classes 4, 6 et 7)
                nom_tiers_ligne: str | None = None
                if compte_eligible_suivi_tiers(cpt_e):
                    # Si le tiers a déjà été choisi via [T] Tiers -> Compte, on l'enregistre directement sans réouvrir le popup
                    liste_pre = tiers_pre_par_compte.get(cpt_e, [])
                    if liste_pre:
                        t_pre = liste_pre.pop(0)
                        definir_partenaire_mouvement(id_mvt_e, t_pre["id_partenaire"])
                        dernier_tiers_choisi = {
                            "id_partenaire": t_pre["id_partenaire"],
                            "nom": t_pre["nom"],
                        }
                        nom_tiers_ligne = t_pre["nom"]
                    else:
                        liste_part_prec = anciens_partenaires_par_compte.get(cpt_e, [])
                        part_prec = liste_part_prec.pop(0) if liste_part_prec else None
                        part_prec_id = (
                            part_prec["id_partenaire"] if part_prec else None
                        )

                        if tiers_applique_tous is not None:
                            definir_partenaire_mouvement(
                                id_mvt_e, tiers_applique_tous["id_partenaire"]
                            )
                            nom_tiers_ligne = tiers_applique_tous["nom"]
                        else:
                            nb_restants_st = nb_suivi_tiers_total - idx_st
                            res_tiers = _choisir_et_valider_tiers_mouvement_popup(
                                stdscr,
                                id_mouvement=id_mvt_e,
                                cpt=cpt_e,
                                libelle_cpt=lib_e,
                                montant=montant_e,
                                sens=sens_e,
                                annee=ex_actif,
                                tiers_initial_id=part_prec_id,
                                tiers_precedent=dernier_tiers_choisi,
                                nb_restants=nb_restants_st,
                                autoriser_aucun=not est_creation,
                            )
                            if res_tiers is not None:
                                definir_partenaire_mouvement(
                                    id_mvt_e, res_tiers["id_partenaire"]
                                )
                                if res_tiers.get("compte_corrige"):
                                    cpt_e = str(res_tiers["compte_corrige"]).strip()
                                    lib_corr = chercher_libelle_compte(
                                        cpt_e, annee=ex_actif
                                    )
                                    if lib_corr:
                                        lib_e = lib_corr
                                if res_tiers["id_partenaire"] is not None:
                                    dernier_tiers_choisi = {
                                        "id_partenaire": res_tiers["id_partenaire"],
                                        "nom": res_tiers["nom"],
                                    }
                                    nom_tiers_ligne = res_tiers["nom"]
                                    if res_tiers.get("appliquer_tous"):
                                        tiers_applique_tous = dernier_tiers_choisi
                            elif part_prec is not None:
                                definir_partenaire_mouvement(
                                    id_mvt_e, part_prec["id_partenaire"]
                                )
                                nom_tiers_ligne = part_prec.get("nom") or None
                    idx_st += 1

                # 3. Date d'échéance tiers (immédiatement après le tiers pour la même ligne classe 4)
                if cpt_e.startswith("4") and obtenir_details_tiers(cpt_e) is not None:
                    liste_ech_prec = anciennes_echeances_par_compte.get(cpt_e, [])
                    ech_prec = liste_ech_prec.pop(0) if liste_ech_prec else ""
                    _demander_echeance_tiers_popup(
                        stdscr,
                        id_mouvement=id_mvt_e,
                        cpt=cpt_e,
                        libelle_cpt=lib_e,
                        montant=montant_e,
                        sens=sens_e,
                        nom_tiers=nom_tiers_ligne,
                        echeance_initiale=ech_prec,
                    )

            # Détection automatique d'une acquisition d'immobilisation (compte 21xxx débité)
            from modules.comptabilite.immobilisations_data import (
                extraire_acquisitions_immo_operation,
            )
            from ui.composants_ui import confirmer_action_popup
            from ui.comptabilite_ui.immobilisations_ui import (
                ouvrir_creation_immo_depuis_journal,
            )

            acquisitions_immo = extraire_acquisitions_immo_operation(id_op_cible)
            for acq in acquisitions_immo:
                if confirmer_action_popup(
                    stdscr,
                    f"Immobilisation {acq['id_compte_immo']} ({acq['valeur_origine']:.2f} €) détectée. Créer sa fiche dans Gestion de l'actif ?",
                ):
                    ouvrir_creation_immo_depuis_journal(stdscr, draw_header_fn, acq)
            break

        elif key == 10:
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    "!! ÉDITION INTERDITE : L'exercice est clôturé !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                continue

            # Édition de la ligne d'en-tête (Date / Libellé)
            if focus_ligne == -1:
                if focus_col == 0:
                    d_saisie = saisir_date_intelligente(
                        win_bas, y_entete, x_date, valeur_initiale=date_op_aff
                    )
                    if d_saisie:
                        dt_op = datetime.strptime(d_saisie, "%d/%m/%Y")
                        if dt_op.year != ex_actif:
                            stdscr.move(h - 1, 2)
                            stdscr.clrtoeol()
                            stdscr.addstr(
                                h - 1,
                                2,
                                f"!! DATE HORS EXERCICE : La date {d_saisie} ne correspond pas à l'exercice {ex_actif} !!",
                                curses.A_REVERSE | curses.A_BOLD,
                            )
                            stdscr.refresh()
                            stdscr.getch()
                            stdscr.move(h - 1, 2)
                            stdscr.clrtoeol()
                            continue
                        date_op_aff = d_saisie
                        focus_col = 1
                else:
                    l_saisi = _saisir_cellule_grille(
                        win_bas, y_entete, x_lib, larg_lib, valeur_initiale=lib_op_aff
                    )
                    if l_saisi is not None:
                        lib_op_aff = " ".join(l_saisi.split())
                        if lib_op_aff:
                            focus_ligne = 0
                            focus_col = 0
                continue

            ligne_ecran_curseur = (
                y_start_grille + (focus_ligne - scroll_offset_grille) * pas_ligne
            )

            if focus_col == 0:
                cpt_saisi = _saisir_cellule_grille(
                    win_bas,
                    ligne_ecran_curseur,
                    5,
                    5,
                    filtre_chars="0123456789/",
                )
                if cpt_saisi is None:
                    continue

                if cpt_saisi == "/":
                    curses.curs_set(1)
                    curses.echo()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    stdscr.addstr(
                        h - 1,
                        2,
                        "Recherche par libellé : ",
                        curses.color_pair(4) | curses.A_BOLD,
                    )
                    recherche_texte = (
                        stdscr.getstr(h - 1, 26, 25).decode("utf-8").strip()
                    )
                    curses.noecho()
                    curses.curs_set(0)
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()

                    res_sel = selectionner_compte_depuis_plan(
                        stdscr, draw_header_fn, recherche_texte
                    )
                    stdscr.clear()
                    if provenance == "BANQUE":
                        draw_header_fn(
                            stdscr,
                            "BNQ",
                            "CRÉATION D'ÉCRITURE DEPUIS LE RELEVÉ BANCAIRE",
                        )
                    else:
                        draw_header_fn(stdscr, "SAI", "PANNEAU DE CONTROLE DU JOURNAL")
                        h_haut_t = max(6, (h - 6) - max(12, min(16, int((h - 6) * 0.42))))
                        win_haut_temp = stdscr.subwin(h_haut_t, w - 4, 4, 2)
                        ops_temp = obtenir_operations_condensees()
                        idx_actif = next(
                            (
                                _i
                                for _i, _op in enumerate(ops_temp)
                                if _op[0] == id_op_cible
                            ),
                            0,
                        )
                        rafraichir_liste_haut(
                            win_haut_temp, ops_temp, idx_actif, max(0, idx_actif - 5), w
                        )
                    stdscr.refresh()
                    if res_sel:
                        lignes_grille[focus_ligne] = [
                            res_sel,
                            lignes_grille[focus_ligne][1],
                            lignes_grille[focus_ligne][2],
                            chercher_libelle_compte(res_sel) or "",
                            lignes_grille[focus_ligne][4],
                        ]
                        focus_col = determiner_colonne_apres_compte(
                            lignes_grille, focus_ligne
                        )
                    continue

                if cpt_saisi == "" or (len(cpt_saisi) < 5 and cpt_saisi.isdigit()):
                    res_sel = selectionner_compte_depuis_plan(
                        stdscr, draw_header_fn, cpt_saisi
                    )
                    stdscr.clear()
                    if provenance == "BANQUE":
                        draw_header_fn(
                            stdscr,
                            "BNQ",
                            "CRÉATION D'ÉCRITURE DEPUIS LE RELEVÉ BANCAIRE",
                        )
                    else:
                        draw_header_fn(stdscr, "SAI", "PANNEAU DE CONTROLE DU JOURNAL")
                        h_haut_t = max(6, (h - 6) - max(12, min(16, int((h - 6) * 0.42))))
                        win_haut_temp = stdscr.subwin(h_haut_t, w - 4, 4, 2)
                        ops_temp = obtenir_operations_condensees()
                        idx_actif = next(
                            (
                                _i
                                for _i, _op in enumerate(ops_temp)
                                if _op[0] == id_op_cible
                            ),
                            0,
                        )
                        rafraichir_liste_haut(
                            win_haut_temp, ops_temp, idx_actif, max(0, idx_actif - 5), w
                        )
                    stdscr.refresh()
                    if res_sel:
                        lignes_grille[focus_ligne] = [
                            res_sel,
                            lignes_grille[focus_ligne][1],
                            lignes_grille[focus_ligne][2],
                            chercher_libelle_compte(res_sel) or "",
                            lignes_grille[focus_ligne][4],
                        ]
                        focus_col = determiner_colonne_apres_compte(
                            lignes_grille, focus_ligne
                        )
                else:
                    lib_found = chercher_libelle_compte(cpt_saisi)
                    if lib_found:
                        lignes_grille[focus_ligne] = [
                            cpt_saisi,
                            lignes_grille[focus_ligne][1],
                            lignes_grille[focus_ligne][2],
                            lib_found,
                            lignes_grille[focus_ligne][4],
                        ]
                        focus_col = determiner_colonne_apres_compte(
                            lignes_grille, focus_ligne
                        )
                    else:
                        lignes_grille[focus_ligne] = ["", 0.0, 0.0, "", None]
                        stdscr.addstr(
                            h - 1,
                            2,
                            "!! COMPTE INVALIDE (5 chiffres requis) !!",
                            curses.A_REVERSE,
                        )
                        stdscr.refresh()
                        stdscr.getch()
                        stdscr.move(h - 1, 2)
                        stdscr.clrtoeol()

            elif focus_col in (1, 2):
                x_cell = 52 if focus_col == 1 else 65
                suggestion_init = calculer_suggestion_montant(
                    lignes_grille, focus_ligne, focus_col
                )
                val_s = _saisir_cellule_grille(
                    win_bas,
                    ligne_ecran_curseur,
                    x_cell,
                    10,
                    filtre_chars="0123456789.,-",
                    valeur_initiale=suggestion_init,
                )
                if val_s is None:
                    continue

                try:
                    mnt = round(float(val_s.replace(",", ".")), 2) if val_s else 0.0
                except ValueError:
                    mnt = 0.0

                if mnt < 0:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    stdscr.addstr(
                        h - 1,
                        2,
                        "!! MONTANT NÉGATIF INTERDIT (Utilisez la colonne opposée) !!",
                        curses.A_REVERSE | curses.A_BOLD,
                    )
                    stdscr.refresh()
                    stdscr.getch()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    continue

                focus_ligne, focus_col, _ = appliquer_saisie_montant_et_avancer(
                    lignes_grille, focus_ligne, focus_col, mnt
                )
            continue


def formulaire_saisie_ecriture(stdscr, draw_header_fn):
    """Point d'entrée : Historique avec filtres avancés, tris et passerelle vers le Grand Livre."""
    global CRITERES_FILTRE_ACTIFS

    stdscr.clear()
    stdscr.refresh()

    h, w = stdscr.getmaxyx()

    h_dispo = max(16, h - 6)
    h_bas = max(12, min(16, int(h_dispo * 0.42)))
    h_haut = max(6, h_dispo - h_bas)
    max_rows_haut = max(1, h_haut - 3)

    win_haut = stdscr.subwin(h_haut, w - 4, 4, 2)
    win_bas = stdscr.subwin(h_bas, w - 4, 4 + h_haut, 2)
    current_row, scroll_offset = 0, 0
    index_mvt_sel = 0

    config_tri = {"critere": "NUMERO", "descendant": True}
    filtre_tiers_actif: dict | None = None

    while True:
        from modules.tiers.tiers_suivi_data import (
            compte_eligible_suivi_tiers,
            lister_id_ops_partenaire,
            lister_suggestions_tiers_pour_compte,
            obtenir_partenaires_operation,
            reaffecter_partenaire_mouvement,
        )

        operations_brutes = obtenir_operations_condensees()
        ids_ops_tiers = (
            lister_id_ops_partenaire(filtre_tiers_actif["id_partenaire"])
            if filtre_tiers_actif
            else None
        )
        operations_filtrees = []

        for op in operations_brutes:
            id_op, date_op, libelle_op, montant_op, num_piece = op
            if ids_ops_tiers is not None and id_op not in ids_ops_tiers:
                continue
            if CRITERES_FILTRE_ACTIFS:
                if CRITERES_FILTRE_ACTIFS["id_op"].strip():
                    if str(num_piece) != CRITERES_FILTRE_ACTIFS["id_op"].strip():
                        continue

                if CRITERES_FILTRE_ACTIFS.get("date", "").strip():
                    if CRITERES_FILTRE_ACTIFS["date"].strip() not in date_op:
                        continue

                if (
                    CRITERES_FILTRE_ACTIFS.get("date_min", "").strip()
                    or CRITERES_FILTRE_ACTIFS.get("date_max", "").strip()
                ):
                    if not evaluer_plage_date(
                        date_op,
                        CRITERES_FILTRE_ACTIFS.get("date_min", ""),
                        CRITERES_FILTRE_ACTIFS.get("date_max", ""),
                        annee_defaut=session.obtenir_exercice_actif(),
                    ):
                        continue

                if CRITERES_FILTRE_ACTIFS["libelle"].strip():
                    if not match_flou(CRITERES_FILTRE_ACTIFS["libelle"], libelle_op):
                        continue

                if not evaluer_plage_numerique(
                    montant_op,
                    CRITERES_FILTRE_ACTIFS["m_global_min"],
                    CRITERES_FILTRE_ACTIFS["m_global_max"],
                ):
                    continue

                if (
                    CRITERES_FILTRE_ACTIFS["m_debit"].strip()
                    or CRITERES_FILTRE_ACTIFS["m_credit"].strip()
                ):
                    mouvements_internes = obtenir_mouvements_operation(id_op)

                    if CRITERES_FILTRE_ACTIFS["m_debit"].strip():
                        try:
                            cible_deb = float(
                                CRITERES_FILTRE_ACTIFS["m_debit"]
                                .replace(" ", "")
                                .replace(",", ".")
                            )
                        except ValueError:
                            continue
                        if not any(
                            abs(m[1] - cible_deb) < 0.005 for m in mouvements_internes
                        ):
                            continue

                    if CRITERES_FILTRE_ACTIFS["m_credit"].strip():
                        try:
                            cible_cred = float(
                                CRITERES_FILTRE_ACTIFS["m_credit"]
                                .replace(" ", "")
                                .replace(",", ".")
                            )
                        except ValueError:
                            continue
                        if not any(
                            abs(m[2] - cible_cred) < 0.005 for m in mouvements_internes
                        ):
                            continue

            operations_filtrees.append(op)

        is_desc = config_tri["descendant"]
        if config_tri["critere"] == "NUMERO":
            operations_filtrees.sort(key=lambda x: (x[4], x[0]), reverse=is_desc)
        elif config_tri["critere"] == "DATE":

            def cle_date_num(x):
                champs = x[1].split("/")
                date_pivot = (
                    f"{champs[2]}{champs[1]}{champs[0]}"
                    if len(champs) == 3
                    else "00000000"
                )
                return (date_pivot, x[4], x[0])

            operations_filtrees.sort(key=cle_date_num, reverse=is_desc)
        elif config_tri["critere"] == "MONTANT":
            operations_filtrees.sort(key=lambda x: x[3] or 0.0, reverse=is_desc)

        stdscr.clear()
        label_titre = "PANNEAU DE CONTROLE DU JOURNAL"
        if CRITERES_FILTRE_ACTIFS:
            label_titre += " [ FILTRE ACTIF ]"
        if filtre_tiers_actif:
            label_titre += f" [ TIERS: {filtre_tiers_actif['nom']} ]"

        tri_label = f" (TRI: {config_tri['critere']} " + ("↓" if is_desc else "↑") + ")"
        draw_header_fn(stdscr, "SAI", label_titre + tri_label)

        mouvements = []
        if not operations_filtrees:
            win_haut.clear()
            win_haut.box()
            win_haut.addstr(
                2,
                4,
                "Aucune opération ne correspond à vos critères. [F] Filtre  [T] Tri  [N] Nouveau",
                curses.color_pair(4) | curses.A_BOLD,
            )
            win_haut.refresh()
            win_bas.clear()
            win_bas.box()
            win_bas.refresh()
        else:
            if current_row >= len(operations_filtrees):
                current_row = max(0, len(operations_filtrees) - 1)

            win_haut.clear()
            win_haut.box()

            col_lib_hdr = "LIBELLÉ DE L'OPÉRATION"
            header_str = f"  {'N° OP':<5} | {'DATE':<10} | {col_lib_hdr:<45} | {'MONTANT GLOBAL':>14}"
            win_haut.addstr(
                1, 4, header_str[: w - 10], curses.color_pair(3) | curses.A_UNDERLINE
            )
            types_operations = obtenir_types_operations()

            for idx in range(
                scroll_offset, min(scroll_offset + max_rows_haut, len(operations_filtrees))
            ):
                (
                    id_op_item,
                    date_op_item,
                    libelle_op_item,
                    montant_op_item,
                    num_piece_item,
                ) = operations_filtrees[idx]

                str_montant = (
                    f"{montant_op_item:.2f}"
                    if (montant_op_item and montant_op_item > 0)
                    else ""
                )

                libelle_nettoye = (
                    str(libelle_op_item).replace("\n", "").replace("\r", "").strip()
                )
                type_item = types_operations.get(id_op_item, "COURANTE")
                if type_item == "OUVERTURE":
                    libelle_nettoye = f"[AN] {libelle_nettoye}"
                elif type_item == "CLOTURE":
                    libelle_nettoye = f"[CL] {libelle_nettoye}"
                libelle_tronque = libelle_nettoye[:45]

                ligne_donnees = f"{num_piece_item:<5} | {date_op_item:<10} | {libelle_tronque:<45} | {str_montant:>14}"
                row_y = 2 + (idx - scroll_offset)
                chaine_finale = ligne_donnees[: w - 16]

                if idx == current_row:
                    win_haut.addstr(
                        row_y,
                        4,
                        f"> {chaine_finale} <",
                        curses.color_pair(2) | curses.A_BOLD,
                    )
                else:
                    win_haut.addstr(
                        row_y, 4, f"  {chaine_finale}  ", curses.color_pair(1)
                    )
            win_haut.refresh()

            id_op_actif, date_op, libelle_op, _, num_piece_actif = operations_filtrees[
                current_row
            ]
            mouvements = obtenir_mouvements_operation(id_op_actif)

            if not mouvements:
                index_mvt_sel = 0
            elif index_mvt_sel >= len(mouvements):
                index_mvt_sel = len(mouvements) - 1

            rafraichir_detail_bas_statique(
                win_bas,
                id_op_actif,
                mouvements,
                w,
                date_op,
                libelle_op,
                "DETAIL DE L'IMPUTATION (LECTURE)",
                index_mvt_actif=index_mvt_sel,
                num_piece=num_piece_actif,
            )

        aide_barre = " [↑/↓] Op [◄/►] Cpt [G] GL [ENTRÉE] Édit [N] Nouv [P] Tiers [R] FiltreTiers [O] AN [F] Filtre [T] Tri [S] Suppr [Q] Quit"
        stdscr.addstr(
            h - 2,
            2,
            aide_barre[: w - 3],
            curses.A_BOLD,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q")):
            break
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            index_mvt_sel = 0
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(operations_filtrees) - 1:
            current_row += 1
            index_mvt_sel = 0
            if current_row >= scroll_offset + max_rows_haut:
                scroll_offset = current_row - max_rows_haut + 1
        elif key == curses.KEY_LEFT and len(mouvements) > 1:
            index_mvt_sel = (index_mvt_sel - 1) % len(mouvements)
        elif key == curses.KEY_RIGHT and len(mouvements) > 1:
            index_mvt_sel = (index_mvt_sel + 1) % len(mouvements)

        elif key in (ord("g"), ord("G")) and mouvements:
            cpt_cible = str(mouvements[index_mvt_sel][0]).strip()
            if cpt_cible:
                afficher_grand_livre(stdscr, draw_header_fn, compte_initial=cpt_cible)
                stdscr.clear()
                stdscr.refresh()

        elif key in (ord("p"), ord("P")) and mouvements:
            m_sel = mouvements[index_mvt_sel]
            cpt_p = str(m_sel[0]).strip()
            deb_p = float(m_sel[1] or 0.0)
            cred_p = float(m_sel[2] or 0.0)
            lib_p = str(m_sel[3] or "")
            id_mvt_p = int(m_sel[4])
            if not compte_eligible_suivi_tiers(cpt_p):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                safe_addstr(
                    stdscr,
                    h - 1,
                    2,
                    f"!! Le compte {cpt_p} n'est pas éligible au suivi tiers (classes 4, 6 et 7 uniquement). !!",
                    curses.A_REVERSE | curses.A_BOLD,
                )
                stdscr.refresh()
                stdscr.getch()
                continue
            part_map = obtenir_partenaires_operation(id_op_actif)
            part_cur = part_map.get(id_mvt_p)
            sens_p = "Débit" if deb_p > 0 else "Crédit"
            montant_p = deb_p if deb_p > 0 else cred_p
            res_p = _choisir_et_valider_tiers_mouvement_popup(
                stdscr,
                id_mouvement=id_mvt_p,
                cpt=cpt_p,
                libelle_cpt=lib_p,
                montant=montant_p,
                sens=sens_p,
                annee=session.obtenir_exercice_actif(),
                tiers_initial_id=part_cur["id_partenaire"] if part_cur else None,
                autoriser_aucun=True,
            )
            if res_p is not None:
                ok_p, msg_p = reaffecter_partenaire_mouvement(
                    id_mvt_p, res_p["id_partenaire"]
                )
                if not ok_p:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    safe_addstr(
                        stdscr,
                        h - 1,
                        2,
                        f"!! {msg_p} !!",
                        curses.A_REVERSE | curses.A_BOLD,
                    )
                    stdscr.refresh()
                    stdscr.getch()
            continue

        elif key in (ord("r"), ord("R")):
            if filtre_tiers_actif is not None:
                filtre_tiers_actif = None
                current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            else:
                res_ft = _demander_tiers_mouvement_popup(
                    stdscr,
                    titre_popup=" FILTRER LE JOURNAL PAR TIERS ",
                    autoriser_creation=False,
                    autoriser_aucun=False,
                )
                if res_ft and res_ft.get("id_partenaire") is not None:
                    filtre_tiers_actif = {
                        "id_partenaire": res_ft["id_partenaire"],
                        "nom": res_ft["nom"],
                    }
                    current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            continue

        elif key in (ord("o"), ord("O")) and operations_filtrees:
            ok_an, msg_an = basculer_type_operation_ouverture(id_op_actif)
            stdscr.move(h - 1, 2)
            stdscr.clrtoeol()
            attr_an = curses.color_pair(2) | curses.A_BOLD if ok_an else curses.A_REVERSE
            safe_addstr(stdscr, h - 1, 2, f" {msg_an} ", attr_an)
            stdscr.refresh()
            stdscr.getch()
            continue

        elif key in (ord("f"), ord("F")):
            if CRITERES_FILTRE_ACTIFS:
                CRITERES_FILTRE_ACTIFS = None
                current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            else:
                resultat_saisie = formulaire_popup_filtrage_avance(
                    stdscr, draw_header_fn, filtres_init=CRITERES_FILTRE_ACTIFS
                )
                if resultat_saisie is not None:
                    a_un_critere = any(
                        str(v or "").strip() for v in resultat_saisie.values()
                    )
                    CRITERES_FILTRE_ACTIFS = resultat_saisie if a_un_critere else None
                    current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            continue

        elif key in (ord("t"), ord("T")):
            res_tri = formulaire_popup_tri_journal(stdscr)
            if res_tri:
                config_tri = res_tri
                current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            continue

        elif key == 10 and operations_filtrees:
            ex_actif = session.obtenir_exercice_actif()
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    f"!! MODIFICATION REFUSÉE : L'exercice {ex_actif} est clôturé !!",
                    curses.A_REVERSE,
                )
                stdscr.refresh()
                stdscr.getch()
                continue
            moteur_masque_saisie_kilometre(
                win_bas,
                stdscr,
                draw_header_fn,
                id_op_actif,
                h,
                w,
                num_piece_affiche=num_piece_actif,
                est_creation=False,
            )

        elif key in (ord("s"), ord("S")) and operations_filtrees:
            motif_suppr = None
            h_bas, w_bas = win_bas.getmaxyx()
            largeur_motif = max(16, min(60, w_bas - 24))
            while True:
                win_bas.clear()
                win_bas.box()
                safe_addstr(
                    win_bas,
                    1,
                    4,
                    f" SUPPRESSION ÉCRITURE N°{num_piece_actif} (ARCHIVÉE DANS MENU 7.2) ",
                    curses.color_pair(4) | curses.A_BOLD,
                )
                safe_addstr(
                    win_bas,
                    3,
                    4,
                    f"Pièce du {date_op} — {libelle_op}"[: max(10, w_bas - 8)],
                    curses.A_BOLD,
                )
                safe_addstr(
                    win_bas,
                    4,
                    4,
                    "Note : Le numéro de pièce ne sera pas réattribué (restauration possible en 7.2).",
                    curses.color_pair(3),
                )
                safe_addstr(
                    win_bas,
                    6,
                    4,
                    "Motif obligatoire : ",
                    curses.color_pair(4) | curses.A_BOLD,
                )
                safe_addstr(
                    win_bas,
                    min(h_bas - 2, 8),
                    4,
                    "[Entrée] Valider le motif | [Échap] Annuler la suppression",
                    curses.color_pair(3),
                )
                win_bas.refresh()
                saisie_m = saisir_texte_utf8(
                    win_bas,
                    6,
                    24,
                    largeur_motif,
                    valeur_init="",
                    retourner_none_si_echap=True,
                )
                if saisie_m is None:
                    motif_suppr = None
                    break
                motif_propre = " ".join(saisie_m.split())
                if motif_propre:
                    motif_suppr = motif_propre
                    break
                safe_addstr(
                    win_bas,
                    min(h_bas - 2, 7),
                    4,
                    " REFUS : Un motif de suppression est obligatoire. Appuyez sur une touche... ",
                    curses.color_pair(5) | curses.A_BOLD,
                )
                win_bas.refresh()
                stdscr.getch()

            if motif_suppr is None:
                continue

            win_bas.clear()
            win_bas.box()
            safe_addstr(
                win_bas,
                1,
                4,
                f" CONFIRMATION SUPPRESSION ÉCRITURE N°{num_piece_actif} ",
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                win_bas,
                3,
                4,
                f"Confirmer la suppression de l'opération du {date_op} ?",
                curses.A_BOLD,
            )
            safe_addstr(
                win_bas,
                4,
                4,
                f"Libellé : {libelle_op}"[: max(10, w_bas - 8)],
            )
            safe_addstr(
                win_bas,
                5,
                4,
                f"Motif   : {motif_suppr}"[: max(10, w_bas - 8)],
                curses.color_pair(3),
            )
            safe_addstr(
                win_bas,
                7,
                4,
                "Appuyez sur [O] pour Confirmer ou [N] pour Annuler.",
                curses.color_pair(4),
            )
            win_bas.refresh()
            conf = stdscr.getch()
            if conf in (ord("o"), ord("O")):
                ok, msg = supprimer_operation_et_mouvements(
                    id_op_actif,
                    motif=motif_suppr,
                    historiser=True,
                    exiger_motif=True,
                )
                if ok:
                    current_row, scroll_offset, index_mvt_sel = 0, 0, 0
                else:
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
                    safe_addstr(
                        stdscr,
                        h - 1,
                        2,
                        f" {msg} "[: max(10, w - 4)],
                        curses.color_pair(5) | curses.A_BOLD,
                    )
                    stdscr.refresh()
                    stdscr.getch()
                    stdscr.move(h - 1, 2)
                    stdscr.clrtoeol()
            continue

        elif key in (ord("n"), ord("N")):
            ex_actif = session.obtenir_exercice_actif()
            if exercice_est_cloture(ex_actif):
                stdscr.move(h - 1, 2)
                stdscr.clrtoeol()
                stdscr.addstr(
                    h - 1,
                    2,
                    f"!! INSERTION REFUSÉE : L'exercice {ex_actif} est clôturé !!",
                    curses.A_REVERSE,
                )
                stdscr.refresh()
                stdscr.getch()
                continue

            if operations_filtrees:
                rafraichir_liste_haut(
                    win_haut, operations_filtrees, -1, scroll_offset, w
                )
            else:
                win_haut.clear()
                win_haut.box()
                win_haut.addstr(2, 4, "Initialisation du journal brut.")
                win_haut.refresh()

            prochain_num = obtenir_prochain_num_piece_exercice(ex_actif)
            current_row, scroll_offset, index_mvt_sel = 0, 0, 0
            moteur_masque_saisie_kilometre(
                win_bas,
                stdscr,
                draw_header_fn,
                None,
                h,
                w,
                num_piece_affiche=prochain_num,
                est_creation=True,
            )
