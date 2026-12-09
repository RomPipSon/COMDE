# ==============================================================================
# FICHIER : ui/banque_ui/rapprochement_ui.py
# RÔLE    : Écrans Curses (code BNQ) de rapprochement bancaire scindé,
#           tris/plages/recherche floue et assistant automatique 4 passes.
# ==============================================================================
import curses
from datetime import datetime
import unicodedata

import core.session as session
from core.bdd import exercice_est_cloture
from modules.banque.banques_auto_data import (
    suggerer_rapprochements_1_pour_1,
    suggerer_rapprochements_1_pour_n,
    suggerer_rapprochements_abonnements,
    suggerer_rapprochements_tiers,
    suggerer_rapprochements_virements_internes,
    valider_suggestions_auto,
)
from modules.banque.banques_data import (
    COMPTE_GAIN_ECART_CAISSE,
    COMPTE_PERTE_ECART_CAISSE,
    calculer_etat_rapprochement,
    calculer_solde_attendu_caisse,
    derapprocher_lot,
    lister_historique_rapprochements_caisse,
    lister_lignes_releve_exercice,
    lister_mouvements_comptables_banque,
    obtenir_compte_bancaire,
    valider_rapprochement,
    valider_rapprochement_caisse,
)
from ui.banque_ui.comptes_iban_ui import (
    selectionner_compte_bancaire_actif as _selectionner_compte_bancaire_actif,
)
from ui.composants_ui import (
    afficher_message_bas as _afficher_message_bas,
    confirmer_action_popup as _confirmer_action_popup,
    safe_addstr as _safe_addstr,
    saisir_champ_popup as _saisir_champ_popup,
    saisir_date_intelligente as _saisir_date_intelligente,
    saisir_texte_utf8 as _saisir_texte_utf8,
)
from utils.filtre_moteur import distance_levenshtein
from utils.montants import ZERO_DECIMAL, arrondir_decimal, vers_decimal


def normaliser_texte(texte: str) -> str:
    """Supprime les accents et passe en minuscules pour le tri et la recherche floue."""
    sans_accents = "".join(
        c
        for c in unicodedata.normalize("NFD", str(texte))
        if unicodedata.category(c) != "Mn"
    )
    return sans_accents.lower().strip()


def _correspond_recherche_floue(requete: str, texte: str) -> bool:
    """Vérifie si les mots de la requête correspondent au texte (avec tolérance Levenshtein)."""
    req_norm = normaliser_texte(requete)
    txt_norm = normaliser_texte(texte)
    if not req_norm:
        return True
    if req_norm in txt_norm:
        return True

    mots_txt = [m for m in txt_norm.split() if len(m) >= 2]
    for mot_req in req_norm.split():
        if mot_req in txt_norm:
            continue
        if len(mot_req) < 4:
            return False
        seuil = 1 if len(mot_req) <= 5 else 2
        if not any(distance_levenshtein(mot_req, m) <= seuil for m in mots_txt):
            return False
    return True


def _date_fr_vers_cle(date_str: str) -> tuple[int, int, int]:
    """Convertit 'JJ/MM/AAAA' en tuple comparable (AAAA, MM, JJ)."""
    try:
        j, m, a = str(date_str).strip().split("/")
        return (int(a), int(m), int(j))
    except Exception:
        return (0, 0, 0)


def _appliquer_tri_et_filtres_rappro(
    lignes: list[dict],
    champ_date: str,
    champ_montant: str,
    champ_libelle: str,
    criteres: dict,
) -> list[dict]:
    """Filtre par libellé flou, plage de dates/montants et trie une liste."""
    res = list(lignes)

    requete_lib = criteres.get("filtre_libelle", "").strip()
    if requete_lib:
        res = [
            x
            for x in res
            if _correspond_recherche_floue(requete_lib, str(x.get(champ_libelle, "")))
        ]

    requete_lot = str(criteres.get("filtre_lot", "") or "").strip().upper()
    if requete_lot:
        res = [
            x
            for x in res
            if requete_lot in str(x.get("code_rapprochement") or "").strip().upper()
        ]

    d_min = criteres.get("date_min", "").strip()
    d_max = criteres.get("date_max", "").strip()
    if len(d_min) == 10 and len(d_max) == 10:
        cle_min = _date_fr_vers_cle(d_min)
        cle_max = _date_fr_vers_cle(d_max)
        if cle_min > cle_max:
            cle_min, cle_max = cle_max, cle_min
        res = [
            x
            for x in res
            if cle_min <= _date_fr_vers_cle(x.get(champ_date, "")) <= cle_max
        ]
    elif len(d_min) == 10:
        cle_cible = _date_fr_vers_cle(d_min)
        res = [x for x in res if _date_fr_vers_cle(x.get(champ_date, "")) == cle_cible]
    elif len(d_max) == 10:
        cle_cible = _date_fr_vers_cle(d_max)
        res = [x for x in res if _date_fr_vers_cle(x.get(champ_date, "")) == cle_cible]

    m_min = criteres.get("montant_min")
    m_max = criteres.get("montant_max")
    en_abs = criteres.get("montant_absolu", False)

    def _val_mnt(item: dict) -> float:
        v = float(item.get(champ_montant, 0.0))
        return abs(v) if en_abs else v

    if m_min is not None and m_max is not None:
        b_min, b_max = (m_min, m_max) if m_min <= m_max else (m_max, m_min)
        res = [x for x in res if (b_min - 0.005) <= _val_mnt(x) <= (b_max + 0.005)]
    elif m_min is not None:
        res = [x for x in res if abs(_val_mnt(x) - m_min) < 0.005]
    elif m_max is not None:
        res = [x for x in res if abs(_val_mnt(x) - m_max) < 0.005]

    mode_tri = criteres.get("tri", "DATE_ASC")
    if mode_tri == "DATE_ASC":
        res.sort(key=lambda x: _date_fr_vers_cle(x.get(champ_date, "")))
    elif mode_tri == "DATE_DESC":
        res.sort(key=lambda x: _date_fr_vers_cle(x.get(champ_date, "")), reverse=True)
    elif mode_tri == "MONTANT_ASC":
        res.sort(key=lambda x: float(x.get(champ_montant, 0.0)))
    elif mode_tri == "MONTANT_DESC":
        res.sort(key=lambda x: float(x.get(champ_montant, 0.0)), reverse=True)
    elif mode_tri == "ABS_DESC":
        res.sort(key=lambda x: abs(float(x.get(champ_montant, 0.0))), reverse=True)
    elif mode_tri == "LIBELLE_ASC":
        res.sort(key=lambda x: normaliser_texte(str(x.get(champ_libelle, ""))))
    elif mode_tri == "LIBELLE_DESC":
        res.sort(
            key=lambda x: normaliser_texte(str(x.get(champ_libelle, ""))), reverse=True
        )

    return res


def _popup_tri_et_plages(stdscr, criteres_actuels: dict) -> dict:
    """Boîte modale Curses de configuration du tri, filtre libellé flou et plages."""
    codes_tri = [
        "DATE_ASC",
        "DATE_DESC",
        "MONTANT_ASC",
        "MONTANT_DESC",
        "ABS_DESC",
        "LIBELLE_ASC",
        "LIBELLE_DESC",
    ]
    libelles_tri = [
        "Date croissante (Anciennes -> Récentes)",
        "Date décroissante (Récentes -> Anciennes)",
        "Montant signé croissant (- -> +)",
        "Montant signé décroissant (+ -> -)",
        "Montant absolu décroissant (Gros montants)",
        "Libellé alphabétique (A -> Z)",
        "Libellé alphabétique inversé (Z -> A)",
    ]

    tri_idx = (
        codes_tri.index(criteres_actuels.get("tri", "DATE_ASC"))
        if criteres_actuels.get("tri") in codes_tri
        else 0
    )
    filtre_lib = criteres_actuels.get("filtre_libelle", "")
    filtre_lot = criteres_actuels.get("filtre_lot", "")
    date_min = criteres_actuels.get("date_min", "")
    date_max = criteres_actuels.get("date_max", "")
    m_min_str = (
        f"{criteres_actuels['montant_min']:.2f}"
        if criteres_actuels.get("montant_min") is not None
        else ""
    )
    m_max_str = (
        f"{criteres_actuels['montant_max']:.2f}"
        if criteres_actuels.get("montant_max") is not None
        else ""
    )
    en_abs = bool(criteres_actuels.get("montant_absolu", False))

    champ_actif = 0
    nb_champs = 9

    while True:
        h, w = stdscr.getmaxyx()
        win_w = min(98, max(64, w - 4))
        win_h = 18
        win = curses.newwin(
            win_h, win_w, max(2, (h - win_h) // 2), max(2, (w - win_w) // 2)
        )
        win.box()
        win.addstr(
            0,
            2,
            " TRI, RECHERCHE LIBELLÉ, LOT & PLAGES (RELEVÉ + COMPTA) ",
            curses.color_pair(4) | curses.A_BOLD,
        )

        lignes_ui = [
            ("Ordre de tri (Espace)", libelles_tri[tri_idx]),
            ("Filtre libellé (flou)", filtre_lib or "(Aucun - '-' pour effacer)"),
            ("Filtre lot (ex: R9002)", filtre_lot or "(Aucun - '-' pour effacer)"),
            ("Date début (JJ/MM/AAAA)", date_min or "(Aucune)"),
            ("Date fin   (JJ/MM/AAAA)", date_max or "(Aucune)"),
            (
                "Mode montant (Espace)",
                "VALEUR ABSOLUE (|x|)" if en_abs else "MONTANT SIGNÉ (+/-)",
            ),
            ("Montant minimum", m_min_str or "(Aucun)"),
            ("Montant maximum", m_max_str or "(Aucun)"),
            ("ACTION", "[ APPLIQUER LE TRI ET LES FILTRES ]"),
        ]

        col_val = 31
        largeur_val = max(16, win_w - col_val - 3)

        for idx, (lbl, val) in enumerate(lignes_ui):
            y_row = 2 + idx + (1 if idx == 8 else 0)
            est_sel = idx == champ_actif
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            pref = "> " if est_sel else "  "
            win.addstr(y_row, 2, f"{pref}{lbl:<24} : ")
            win.addstr(y_row, col_val, f"{val[:largeur_val]:<{largeur_val}}", attr)

        pied = " [↑/↓] Champ  [ESP] Basculer  [ENT] Éditer/Valider  [Z] Réinit.  [Q] Annuler "
        win.addstr(
            win_h - 2,
            2,
            pied[: win_w - 4],
            curses.A_DIM,
        )
        win.touchwin()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return criteres_actuels
        elif key == curses.KEY_UP:
            champ_actif = (champ_actif - 1) % nb_champs
        elif key in (curses.KEY_DOWN, 9):
            champ_actif = (champ_actif + 1) % nb_champs
        elif key in (ord("z"), ord("Z")):
            return {
                "tri": "DATE_ASC",
                "filtre_libelle": "",
                "filtre_lot": "",
                "date_min": "",
                "date_max": "",
                "montant_min": None,
                "montant_max": None,
                "montant_absolu": False,
            }
        elif key == ord(" "):
            if champ_actif == 0:
                tri_idx = (tri_idx + 1) % len(codes_tri)
            elif champ_actif == 5:
                en_abs = not en_abs
        elif key == 10:
            if champ_actif == 0:
                tri_idx = (tri_idx + 1) % len(codes_tri)
            elif champ_actif == 1:
                s = _saisir_champ_popup(win, 3, col_val, min(32, largeur_val), "")
                filtre_lib = "" if s == "-" else s
            elif champ_actif == 2:
                s = _saisir_champ_popup(win, 4, col_val, 14, "")
                filtre_lot = "" if s == "-" else s.strip().upper()
            elif champ_actif == 3:
                s = _saisir_champ_popup(win, 5, col_val, 12, "")
                date_min = "" if s == "-" else s
            elif champ_actif == 4:
                s = _saisir_champ_popup(win, 6, col_val, 12, "")
                date_max = "" if s == "-" else s
            elif champ_actif == 5:
                en_abs = not en_abs
            elif champ_actif == 6:
                s = _saisir_champ_popup(win, 8, col_val, 14, "").replace(",", ".")
                m_min_str = "" if s == "-" else s
            elif champ_actif == 7:
                s = _saisir_champ_popup(win, 9, col_val, 14, "").replace(",", ".")
                m_max_str = "" if s == "-" else s
            elif champ_actif == 8:
                try:
                    m_min_val = float(m_min_str) if m_min_str.strip() else None
                except ValueError:
                    m_min_val = None
                try:
                    m_max_val = float(m_max_str) if m_max_str.strip() else None
                except ValueError:
                    m_max_val = None

                return {
                    "tri": codes_tri[tri_idx],
                    "filtre_libelle": filtre_lib.strip(),
                    "filtre_lot": filtre_lot.strip().upper(),
                    "date_min": date_min.strip(),
                    "date_max": date_max.strip(),
                    "montant_min": m_min_val,
                    "montant_max": m_max_val,
                    "montant_absolu": en_abs,
                }


def _executer_assistant_rapprochement_auto(
    stdscr, draw_header_fn, compte_banque: dict, annee: int
):
    """Assistant en 4 passes : 1) 1 <-> 1, 2) 1 <-> N, 3) Créances/Dettes Tiers, 4) Abonnements."""
    id_cb = compte_banque["id_compte_banque"]
    h, _ = stdscr.getmaxyx()

    def _afficher_passe(
        titre_passe: str,
        suggestions: list[dict],
        etiquette_suivant: str,
        mode_passe: str = "COMPTA",
    ) -> bool:
        """Affiche une passe de suggestions et retourne True si l'utilisateur souhaite continuer."""
        if not suggestions:
            return True

        coches = {i for i, s in enumerate(suggestions) if s["score"] >= 75}
        idx_sel = 0
        scroll = 0

        while True:
            stdscr.clear()
            h, w = stdscr.getmaxyx()
            draw_header_fn(
                stdscr,
                "BNQ",
                f"{titre_passe} : {compte_banque['nom_banque']} ({len(coches)}/{len(suggestions)} COCHÉES)",
            )

            win = curses.newwin(max(8, h - 7), w - 4, 4, 2)
            win.box()
            if mode_passe == "TIERS":
                titre_cadre = f" CRÉANCES/DETTES TIERS ({len(suggestions)}) — Valider = Règlement + Lettrage + Rapprochement "
                col_droite = "CRÉANCE / DETTE TIERS (ÉCH. OU OP.)"
            elif mode_passe == "ABO":
                titre_cadre = f" ÉCHÉANCES D'ABONNEMENTS ({len(suggestions)}) — Valider = Comptabilisation + Rapprochement "
                col_droite = "ABONNEMENT À VENIR (DATE ÉCHÉANCE)"
            else:
                titre_cadre = f" PROPOSITIONS AUTOMATIQUES ({len(suggestions)}) "
                col_droite = "COMPTABILITÉ RATTACHÉE"

            win.addstr(
                0,
                2,
                titre_cadre[: max(1, w - 8)],
                curses.color_pair(4) | curses.A_BOLD,
            )

            largeur_bloc = max(12, (w - 48) // 2)
            entete = (
                f" {'SEL':<3} {'TYPE':<4} {'CONF':<5} {'MONTANT':>10} | "
                f"{'RELEVÉ BANCAIRE':<{largeur_bloc}} | "
                f"{col_droite:<{largeur_bloc}}"
            )
            win.addstr(
                1, 2, entete[: max(1, w - 8)], curses.A_UNDERLINE | curses.color_pair(3)
            )

            max_rows = max(1, (h - 7) - 4)
            if idx_sel < scroll:
                scroll = idx_sel
            elif idx_sel >= scroll + max_rows:
                scroll = idx_sel - max_rows + 1

            for i, sug in enumerate(suggestions[scroll : scroll + max_rows]):
                idx_reel = scroll + i
                est_sel = idx_reel == idx_sel
                est_coche = idx_reel in coches
                coche_txt = "[X]" if est_coche else "[ ]"
                rel = sug["releve"]
                cpts = sug["comptas"]

                lib_rel = str(rel["libelle"]).replace("\n", " ").strip()
                txt_rel = f"{rel['date_operation']} {lib_rel}"

                if sug.get("mode") == "TIERS":
                    c0 = next(iter(cpts))
                    prefix_dt = "Éch" if sug.get("source_date") == "ECHEANCE" else "Op"
                    lib_c = str(c0["libelle_op"]).replace("\n", " ").strip()
                    txt_cpt = f"{prefix_dt}:{c0['date_op']} [{c0['id_compte']}] {lib_c}"
                    badge_type = (
                        "CRÉA" if sug.get("nature_tiers") == "CREANCE" else "DETT"
                    )
                elif sug.get("mode") == "ABO":
                    c0 = next(iter(cpts))
                    lib_c = str(c0["libelle_op"]).replace("\n", " ").strip()
                    txt_cpt = f"Éch:{c0['date_op']} [{c0['id_compte']}] {lib_c}"
                    badge_type = "ABO"
                elif len(cpts) == 1:
                    c0 = next(iter(cpts))
                    lib_c = str(c0["libelle_op"]).replace("\n", " ").strip()
                    txt_cpt = f"{c0['date_op']} [{c0['id_compte']}] {lib_c}"
                    badge_type = sug["mode"]
                else:
                    detail_c = " + ".join(
                        f"{c['montant_banque']:+.2f}({c['date_op'][:5]})" for c in cpts
                    )
                    txt_cpt = f"{len(cpts)} écritures : {detail_c}"
                    badge_type = sug["mode"]

                ligne = (
                    f" {coche_txt:<3} {badge_type:<4} {sug['score']:>3}% {sug['montant']:>+10.2f} | "
                    f"{txt_rel[:largeur_bloc]:<{largeur_bloc}} | "
                    f"{txt_cpt[:largeur_bloc]:<{largeur_bloc}}"
                )
                if est_sel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif est_coche:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                win.addstr(2 + i, 2, ligne[: max(1, w - 8)], attr)

            pied = f" [ESP] Cocher  [T] Tout cocher  [ENTRÉE] Valider la sélection  [N] {etiquette_suivant}  [Q] Quitter "
            stdscr.addstr(h - 2, 2, pied[: max(1, w - 3)], curses.A_DIM)
            stdscr.refresh()
            win.touchwin()
            win.refresh()

            key = stdscr.getch()
            if key in (ord("q"), ord("Q"), 27):
                return False
            elif key in (ord("n"), ord("N")):
                return True
            elif key == curses.KEY_UP and idx_sel > 0:
                idx_sel -= 1
            elif key == curses.KEY_DOWN and idx_sel < len(suggestions) - 1:
                idx_sel += 1
            elif key == ord(" "):
                if idx_sel in coches:
                    coches.remove(idx_sel)
                else:
                    coches.add(idx_sel)
            elif key in (ord("t"), ord("T")):
                if len(coches) == len(suggestions):
                    coches.clear()
                else:
                    coches = set(range(len(suggestions)))
            elif key == 10:
                if not coches:
                    _afficher_message_bas(
                        stdscr,
                        h,
                        "Cochez au moins une proposition avec [ESPACE] (ou [N] pour passer).",
                        est_erreur=True,
                    )
                    continue
                a_valider = [suggestions[i] for i in sorted(coches)]
                ok, msg, _ = valider_suggestions_auto(id_cb, annee, a_valider)
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    return True

    # PASSE 1/5 : Correspondances unitaires 1 <-> 1
    sug_1_1 = suggerer_rapprochements_1_pour_1(id_cb, annee)
    continuer = _afficher_passe(
        "AUTO PASSE 1/5 (1 RELEVÉ <-> 1 COMPTA)",
        sug_1_1,
        "Passer aux lots 1-N",
    )
    if not continuer:
        return

    # PASSE 2/5 : Regroupements 1 <-> N sur les lignes restantes
    sug_1_n = suggerer_rapprochements_1_pour_n(id_cb, annee)
    continuer = _afficher_passe(
        "AUTO PASSE 2/5 (1 RELEVÉ <-> N ÉCRITURES COMPTA)",
        sug_1_n,
        "Passer aux créances/dettes tiers",
    )
    if not continuer:
        return

    # PASSE 3/5 : Créances & Dettes Tiers (règlement + lettrage + rapprochement)
    sug_tiers = suggerer_rapprochements_tiers(id_cb, annee)
    if not sug_tiers:
        _afficher_message_bas(
            stdscr,
            h,
            "Passe 3/5 (Créances & Dettes Tiers) : aucune correspondance détectée.",
            est_erreur=False,
        )
    else:
        continuer = _afficher_passe(
            "AUTO PASSE 3/5 (CRÉANCES & DETTES TIERS)",
            sug_tiers,
            "Passer aux abonnements",
            mode_passe="TIERS",
        )
        if not continuer:
            return

    # PASSE 4/5 : Échéances d'abonnements à venir (comptabilisation anticipée + rapprochement)
    sug_abo = suggerer_rapprochements_abonnements(id_cb, annee)
    if not sug_abo:
        _afficher_message_bas(
            stdscr,
            h,
            "Passe 4/5 (Échéances d'abonnements) : aucune échéance non comptabilisée détectée.",
            est_erreur=False,
        )
    else:
        continuer = _afficher_passe(
            "AUTO PASSE 4/5 (ÉCHÉANCES D'ABONNEMENTS)",
            sug_abo,
            "Passer aux virements internes (0 €)",
            mode_passe="ABO",
        )
        if not continuer:
            return

    # PASSE 5/5 : Virements internes intra-banque s'annulant à 0,00 € (ex. 51240 <-> 51210)
    sug_int = suggerer_rapprochements_virements_internes(id_cb, annee)
    if not sug_int:
        _afficher_message_bas(
            stdscr,
            h,
            "Passe 5/5 (Virements internes 0 €) : aucun mouvement interne à neutraliser.",
            est_erreur=False,
        )
        return

    _afficher_passe(
        "AUTO PASSE 5/5 (VIREMENTS INTERNES INTRA-BANQUE 0,00 €)",
        sug_int,
        "Terminer",
    )


def _afficher_rapprochement_caisse(stdscr, draw_header_fn, compte_caisse: dict):
    """Écran spécial de rapprochement / inventaire de caisse (liquide) avec constatation d'écart."""
    curses.curs_set(0)
    ex_actif = session.obtenir_exercice_actif()
    id_cb = compte_caisse["id_compte_banque"]
    cpts_lies = compte_caisse.get("comptes_lies", [])
    cpt_caisse = cpts_lies[0] if cpts_lies else "53xxx"

    date_ctrl = datetime.now().strftime("%d/%m/%Y")
    if not date_ctrl.endswith(f"/{ex_actif}"):
        date_ctrl = f"31/12/{ex_actif}"
    montant_reel_str = ""
    justification = ""
    champ_actif = 1  # 0=Date, 1=Montant réel, 2=Justification, 3=Valider
    scroll_hist = 0
    msg_err = ""

    while True:
        h, w = stdscr.getmaxyx()
        attendu = calculer_solde_attendu_caisse(id_cb, ex_actif)
        historique = lister_historique_rapprochements_caisse(id_cb, ex_actif)
        est_cloture = exercice_est_cloture(ex_actif)

        ecart_dec = None
        reel_dec = None
        if montant_reel_str.strip():
            try:
                reel_dec = arrondir_decimal(
                    vers_decimal(montant_reel_str.replace(",", "."))
                )
                ecart_dec = arrondir_decimal(reel_dec - attendu)
            except Exception:
                reel_dec = None
                ecart_dec = None

        stdscr.clear()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"RAPPROCHEMENT DE CAISSE — {compte_caisse['libelle']} ({ex_actif})",
        )

        # Cadre supérieur : saisie du comptage physique
        h_form = 13
        w_box = max(60, w - 4)
        win_f = curses.newwin(h_form, w_box, 4, 2)
        win_f.box()
        _safe_addstr(
            win_f,
            0,
            2,
            f" COMPTAGE PHYSIQUE DE CAISSE (Compte {cpt_caisse}) ",
            curses.color_pair(4) | curses.A_BOLD,
        )
        _safe_addstr(
            win_f,
            2,
            3,
            f"  Montant attendu (solde compta) : {attendu:,.2f} €".replace(",", " "),
            curses.color_pair(3) | curses.A_BOLD,
        )

        champs_aff = [
            ("1. Date du comptage (JJ/MM/AAAA)", date_ctrl),
            (
                "2. Montant réel compté (€)",
                montant_reel_str if montant_reel_str else "(appuyez sur ENTRÉE)",
            ),
            (
                "3. Justification (si écart)",
                justification if justification else "(vide)",
            ),
            ("ACTION", "[ VALIDER LE RAPPROCHEMENT DE CAISSE ]"),
        ]
        for idx, (lbl, val) in enumerate(champs_aff):
            y_r = 4 + idx + (1 if idx == 3 else 0)
            est_sel = idx == champ_actif
            pref = "> " if est_sel else "  "
            attr_v = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            _safe_addstr(win_f, y_r, 3, f"{pref}{lbl:<32} : ")
            _safe_addstr(win_f, y_r, 39, f"{val[: max(10, w_box - 42)]}", attr_v)

        # Prévisualisation de l'écart et de l'écriture générée
        if ecart_dec is not None:
            if ecart_dec == ZERO_DECIMAL:
                txt_ec = "Écart : 0.00 € — Caisse juste (aucune écriture d'écart à générer)."
                attr_ec = curses.color_pair(2) | curses.A_BOLD
            elif ecart_dec < ZERO_DECIMAL:
                txt_ec = (
                    f"Écart : {ecart_dec:+.2f} € (PERTE) -> Écriture : "
                    f"Débit {COMPTE_PERTE_ECART_CAISSE} (Perte écart caisse) / Crédit {cpt_caisse}"
                )
                attr_ec = curses.color_pair(5) | curses.A_BOLD
            else:
                txt_ec = (
                    f"Écart : {ecart_dec:+.2f} € (GAIN)  -> Écriture : "
                    f"Débit {cpt_caisse} / Crédit {COMPTE_GAIN_ECART_CAISSE} (Gain écart caisse)"
                )
                attr_ec = curses.color_pair(4) | curses.A_BOLD
            _safe_addstr(win_f, 10, 3, txt_ec[: w_box - 6], attr_ec)
        elif est_cloture:
            _safe_addstr(
                win_f,
                10,
                3,
                f"EXERCICE {ex_actif} CLÔTURÉ — Consultation uniquement.",
                curses.color_pair(5) | curses.A_BOLD,
            )

        if msg_err:
            _safe_addstr(
                win_f, 11, 3, f"Erreur : {msg_err}"[: w_box - 6], curses.color_pair(5) | curses.A_BOLD
            )

        # Cadre inférieur : historique des comptages de caisse
        y_hist = 4 + h_form
        h_hist = max(6, h - y_hist - 3)
        win_h = curses.newwin(h_hist, w_box, y_hist, 2)
        win_h.box()
        _safe_addstr(
            win_h,
            0,
            2,
            f" HISTORIQUE DES COMPTAGES DE CAISSE ({len(historique)}) ",
            curses.color_pair(3) | curses.A_BOLD,
        )
        w_just = max(12, w_box - 58)
        ent_h = f" {'DATE':<10} | {'ATTENDU':>9} | {'RÉEL':>9} | {'ÉCART':>9} | {'PIÈCE':<6} | {'JUSTIFICATION':<{w_just}}"
        _safe_addstr(win_h, 1, 2, ent_h[: w_box - 4], curses.color_pair(3) | curses.A_UNDERLINE)

        max_rows_h = max(1, h_hist - 3)
        scroll_hist = max(0, min(scroll_hist, max(0, len(historique) - max_rows_h)))
        if not historique:
            _safe_addstr(
                win_h, 2, 4, "Aucun comptage de caisse enregistré sur cet exercice.", curses.A_DIM
            )
        else:
            for i, row in enumerate(historique[scroll_hist : scroll_hist + max_rows_h]):
                piece_txt = f"#{row['num_piece']}" if row.get("num_piece") else "—"
                ec_val = float(row["ecart"])
                ligne_h = (
                    f" {row['date_controle']:<10} | {float(row['montant_attendu']):>9.2f} | "
                    f"{float(row['montant_reel']):>9.2f} | {ec_val:>+9.2f} | "
                    f"{piece_txt:<6} | {str(row['justification'])[:w_just]:<{w_just}}"
                )
                attr_h = (
                    curses.color_pair(5)
                    if ec_val < -0.004
                    else (curses.color_pair(4) if ec_val > 0.004 else curses.color_pair(2))
                )
                _safe_addstr(win_h, 2 + i, 2, ligne_h[: w_box - 4], attr_h)

        _safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ   [ENTRÉE] Saisir   [V] Valider   [PgUp/PgDn] Historique   [Q/ÉCHAP] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()
        win_f.touchwin()
        win_f.refresh()
        win_h.touchwin()
        win_h.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == curses.KEY_UP:
            champ_actif = (champ_actif - 1) % 4
        elif key in (curses.KEY_DOWN, 9):
            champ_actif = (champ_actif + 1) % 4
        elif key == curses.KEY_PPAGE and scroll_hist > 0:
            scroll_hist -= 1
        elif key == curses.KEY_NPAGE:
            scroll_hist += 1
        elif key in (10, 13, curses.KEY_ENTER):
            if champ_actif == 0:
                res_d = _saisir_date_intelligente(win_f, 4, 39, valeur_initiale=date_ctrl)
                if res_d:
                    date_ctrl = res_d
                    champ_actif = 1
            elif champ_actif == 1:
                res_m = _saisir_texte_utf8(
                    win_f,
                    5,
                    39,
                    14,
                    valeur_init=montant_reel_str,
                    filtre_chars="0123456789.,",
                    retourner_none_si_echap=True,
                )
                if res_m is not None:
                    montant_reel_str = res_m.replace(",", ".")
                    champ_actif = 2
            elif champ_actif == 2:
                res_j = _saisir_texte_utf8(
                    win_f,
                    6,
                    39,
                    min(90, max(20, w_box - 43)),
                    valeur_init=justification,
                    retourner_none_si_echap=True,
                )
                if res_j is not None:
                    justification = res_j
                    champ_actif = 3
            elif champ_actif == 3:
                key = ord("v")

        if key in (ord("v"), ord("V")):
            if est_cloture:
                msg_err = f"L'exercice {ex_actif} est clôturé."
                continue
            if not montant_reel_str.strip() or reel_dec is None:
                msg_err = "Veuillez saisir un montant réel valide."
                champ_actif = 1
                continue
            if ecart_dec != ZERO_DECIMAL and not justification.strip():
                msg_err = "Une justification est obligatoire lorsqu'il y a un écart."
                champ_actif = 2
                continue

            if ecart_dec == ZERO_DECIMAL:
                question = f"Valider la caisse conforme à {reel_dec:.2f} € ?"
            elif ecart_dec < ZERO_DECIMAL:
                question = (
                    f"Constater une PERTE de {abs(ecart_dec):.2f} € "
                    f"(Débit {COMPTE_PERTE_ECART_CAISSE} / Crédit {cpt_caisse}) ?"
                )
            else:
                question = (
                    f"Constater un GAIN de +{ecart_dec:.2f} € "
                    f"(Débit {cpt_caisse} / Crédit {COMPTE_GAIN_ECART_CAISSE}) ?"
                )

            if _confirmer_action_popup(stdscr, question):
                ok, msg, _ = valider_rapprochement_caisse(
                    id_compte_banque=id_cb,
                    montant_reel=reel_dec,
                    justification=justification,
                    date_controle=date_ctrl,
                    annee=ex_actif,
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    montant_reel_str = ""
                    justification = ""
                    champ_actif = 1


def afficher_rapprochement_bancaire(stdscr, draw_header_fn):
    """Écran scindé de rapprochement bancaire (ou rapprochement spécial Caisse si type CAISSE)."""
    ex_actif = session.obtenir_exercice_actif()
    compte_banque = _selectionner_compte_bancaire_actif(
        stdscr,
        draw_header_fn,
        f"RAPPROCHEMENT BANCAIRE / CAISSE (EXERCICE {ex_actif}) - CHOIX DU COMPTE",
    )
    if not compte_banque:
        return

    if str(compte_banque.get("type_compte") or "BANQUE").upper() == "CAISSE":
        _afficher_rapprochement_caisse(stdscr, draw_header_fn, compte_banque)
        return

    id_cb = compte_banque["id_compte_banque"]
    panneau_actif = 0
    uniquement_non_rap = True

    criteres_tri = {
        "tri": "DATE_ASC",
        "filtre_libelle": "",
        "filtre_lot": "",
        "date_min": "",
        "date_max": "",
        "montant_min": None,
        "montant_max": None,
        "montant_absolu": False,
    }

    idx_rel = 0
    scroll_rel = 0
    sel_rel: set[int] = set()

    idx_cpt = 0
    scroll_cpt = 0
    sel_cpt: set[int] = set()

    while True:
        brut_rel = lister_lignes_releve_exercice(
            id_cb, ex_actif, uniquement_non_rapprochees=uniquement_non_rap
        )
        brut_cpt = lister_mouvements_comptables_banque(
            id_cb, ex_actif, uniquement_non_rapproches=uniquement_non_rap
        )

        lignes_rel = _appliquer_tri_et_filtres_rappro(
            brut_rel, "date_operation", "montant", "libelle", criteres_tri
        )
        lignes_cpt = _appliquer_tri_et_filtres_rappro(
            brut_cpt, "date_op", "montant_banque", "libelle_op", criteres_tri
        )

        etat = calculer_etat_rapprochement(id_cb, ex_actif) or {}

        if idx_rel >= len(lignes_rel):
            idx_rel = max(0, len(lignes_rel) - 1)
        if idx_cpt >= len(lignes_cpt):
            idx_cpt = max(0, len(lignes_cpt) - 1)

        tot_rel_sel = round(
            sum(l["montant"] for l in brut_rel if l["id"] in sel_rel), 2
        )
        tot_cpt_sel = round(
            sum(m["montant_banque"] for m in brut_cpt if m["id_mouvement"] in sel_cpt),
            2,
        )
        ecart_sel = round(tot_rel_sel - tot_cpt_sel, 2)
        est_equilibre = len(sel_rel) > 0 and len(sel_cpt) > 0 and abs(ecart_sel) < 0.005

        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "BNQ",
            f"RAPPROCHEMENT : {compte_banque['nom_banque']} ({compte_banque['iban']}) - EX. {ex_actif}",
        )

        filtre_lbl = "NON RAPPROCHÉS" if uniquement_non_rap else "TOUTES LIGNES"
        plage_active = bool(
            criteres_tri["filtre_libelle"]
            or criteres_tri.get("filtre_lot")
            or criteres_tri["date_min"]
            or criteres_tri["date_max"]
            or criteres_tri["montant_min"] is not None
            or criteres_tri["montant_max"] is not None
        )
        tag_tri = f"Tri:{criteres_tri['tri']}" + (" +FILTRE" if plage_active else "")

        solde_rel_rap = etat.get("releve_rapproche", 0.0)
        solde_cpt_rap = etat.get("compta_rapproche", 0.0)
        ecart_glob = etat.get("ecart_rapproche", 0.0)
        reste_rel = etat.get("releve_non_rapproche", 0.0)
        reste_cpt = etat.get("compta_non_rapproche", 0.0)

        barre_haut = (
            f" [{filtre_lbl} | {tag_tri}] | Déjà Rapproché -> Rel: {solde_rel_rap:+.2f} "
            f"| Cpt: {solde_cpt_rap:+.2f} (Écart: {ecart_glob:+.2f}) "
            f"| Reste -> Rel: {reste_rel:+.2f} / Cpt: {reste_cpt:+.2f} "
        )
        stdscr.addstr(4, 2, barre_haut[: max(1, w - 4)], curses.color_pair(4))

        statut_eq = "OK [R] POUR VALIDER" if est_equilibre else "EN ATTENTE D'ÉQUILIBRE"
        barre_sel = (
            f" POINTAGE EN COURS ({statut_eq}) -> "
            f"Relevé ({len(sel_rel)}): {tot_rel_sel:+.2f} EUR  |  "
            f"Compta ({len(sel_cpt)}): {tot_cpt_sel:+.2f} EUR  |  "
            f"ÉCART: {ecart_sel:+.2f} EUR "
        )
        attr_sel_bar = (
            curses.color_pair(2) | curses.A_BOLD
            if est_equilibre
            else (
                curses.A_REVERSE | curses.A_BOLD
                if (sel_rel or sel_cpt)
                else curses.color_pair(4)
            )
        )
        stdscr.addstr(5, 2, barre_sel[: max(1, w - 4)], attr_sel_bar)

        win_y = 7
        win_h = max(8, h - 10)

        w_gauche = max(30, (w - 4) // 2)
        w_droite = max(30, (w - 4) - w_gauche)

        win_g = curses.newwin(win_h, w_gauche, win_y, 2)
        win_d = curses.newwin(win_h, w_droite, win_y, 2 + w_gauche)
        win_g.box()
        win_d.box()

        titre_g = f" 1. RELEVÉ BANCAIRE ({len(lignes_rel)}/{len(brut_rel)}) "
        titre_d = f" 2. COMPTABILITÉ ({len(lignes_cpt)}/{len(brut_cpt)}) "
        win_g.addstr(
            0,
            2,
            titre_g[: w_gauche - 4],
            (curses.color_pair(2) | curses.A_BOLD)
            if panneau_actif == 0
            else curses.A_DIM,
        )
        win_d.addstr(
            0,
            2,
            titre_d[: w_droite - 4],
            (curses.color_pair(2) | curses.A_BOLD)
            if panneau_actif == 1
            else curses.A_DIM,
        )

        lib_g_w = max(8, w_gauche - 36)
        ent_g = f" {'SEL':<3} {'DATE':<10} {'LIBELLÉ':<{lib_g_w}} {'LOT':<5} {'MONTANT':>10}"
        win_g.addstr(
            1, 1, ent_g[: w_gauche - 2], curses.A_UNDERLINE | curses.color_pair(3)
        )

        lib_d_w = max(8, w_droite - 43)
        ent_d = (
            f" {'SEL':<3} {'CPT':<5} {'DATE':<10} {'LIBELLÉ':<{lib_d_w}} "
            f"{'LOT':<5} {'MONTANT':>10}"
        )
        win_d.addstr(
            1, 1, ent_d[: w_droite - 2], curses.A_UNDERLINE | curses.color_pair(3)
        )

        max_rows = max(1, win_h - 3)

        if idx_rel < scroll_rel:
            scroll_rel = idx_rel
        elif idx_rel >= scroll_rel + max_rows:
            scroll_rel = idx_rel - max_rows + 1

        if not lignes_rel:
            win_g.addstr(3, 2, "Aucune ligne de relevé.", curses.A_DIM)
        else:
            for i in range(scroll_rel, min(len(lignes_rel), scroll_rel + max_rows)):
                lr = lignes_rel[i]
                y = 2 + (i - scroll_rel)
                coche = "[X]" if lr["id"] in sel_rel else "[ ]"
                lot = lr["code_rapprochement"] or "-----"
                lib = str(lr["libelle"]).replace("\n", " ").strip()[:lib_g_w]
                txt = (
                    f" {coche:<3} {lr['date_operation']:<10} {lib:<{lib_g_w}} "
                    f"{lot:<5} {lr['montant']:>+10.2f}"
                )
                if panneau_actif == 0 and i == idx_rel:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif lr["est_rapproche"] == 1:
                    attr = curses.A_DIM
                elif lr["id"] in sel_rel:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                win_g.addstr(y, 1, txt[: w_gauche - 2], attr)

        if idx_cpt < scroll_cpt:
            scroll_cpt = idx_cpt
        elif idx_cpt >= scroll_cpt + max_rows:
            scroll_cpt = idx_cpt - max_rows + 1

        if not lignes_cpt:
            win_d.addstr(3, 2, "Aucune écriture comptable.", curses.A_DIM)
        else:
            for i in range(scroll_cpt, min(len(lignes_cpt), scroll_cpt + max_rows)):
                mc = lignes_cpt[i]
                y = 2 + (i - scroll_cpt)
                coche = "[X]" if mc["id_mouvement"] in sel_cpt else "[ ]"
                lot = mc["code_rapprochement"] or "-----"
                lib = str(mc["libelle_op"]).replace("\n", " ").strip()[:lib_d_w]
                txt = (
                    f" {coche:<3} {mc['id_compte']:<5} {mc['date_op']:<10} "
                    f"{lib:<{lib_d_w}} {lot:<5} {mc['montant_banque']:>+10.2f}"
                )
                if panneau_actif == 1 and i == idx_cpt:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif mc["est_rapproche"] == 1:
                    attr = curses.A_DIM
                elif mc["id_mouvement"] in sel_cpt:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                win_d.addstr(y, 1, txt[: w_droite - 2], attr)

        stdscr.addstr(
            h - 2,
            2,
            " [TAB] Panneau [ESP] Pointer [A] Auto [E] Éditer [N] Nouv. [T] Tri [R] Rappr. [D] Dé-rap. [F] Filtre [Q] Retour "[
                : max(1, w - 3)
            ],
            curses.A_DIM,
        )
        stdscr.refresh()
        win_g.touchwin()
        win_g.refresh()
        win_d.touchwin()
        win_d.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == 9:
            panneau_actif = 1 - panneau_actif
        elif key == curses.KEY_LEFT:
            panneau_actif = 0
        elif key == curses.KEY_RIGHT:
            panneau_actif = 1
        elif key == curses.KEY_UP:
            if panneau_actif == 0 and idx_rel > 0:
                idx_rel -= 1
            elif panneau_actif == 1 and idx_cpt > 0:
                idx_cpt -= 1
        elif key == curses.KEY_DOWN:
            if panneau_actif == 0 and idx_rel < len(lignes_rel) - 1:
                idx_rel += 1
            elif panneau_actif == 1 and idx_cpt < len(lignes_cpt) - 1:
                idx_cpt += 1
        elif key in (ord("t"), ord("T")):
            criteres_tri = _popup_tri_et_plages(stdscr, criteres_tri)
            if criteres_tri.get("filtre_lot"):
                uniquement_non_rap = False
            idx_rel, scroll_rel = 0, 0
            idx_cpt, scroll_cpt = 0, 0
        elif key in (ord("f"), ord("F")):
            uniquement_non_rap = not uniquement_non_rap
            sel_rel.clear()
            sel_cpt.clear()
            idx_rel, scroll_rel = 0, 0
            idx_cpt, scroll_cpt = 0, 0
        elif key in (ord("e"), ord("E")):
            if panneau_actif != 1 or not lignes_cpt:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Placez le curseur sur une écriture comptable (panneau droit) pour l'éditer.",
                    est_erreur=True,
                )
            else:
                from ui.comptabilite_ui.journal_ecritures import (
                    moteur_masque_saisie_kilometre,
                )

                if exercice_est_cloture(ex_actif):
                    _afficher_message_bas(
                        stdscr,
                        h,
                        f"Édition interdite : l'exercice {ex_actif} est clôturé.",
                        est_erreur=True,
                    )
                else:
                    mc = lignes_cpt[idx_cpt]
                    id_op_cible = mc["id_op"]
                    num_piece_aff = mc.get("num_piece", id_op_cible)
                    win_edit = curses.newwin(max(14, h - 6), max(60, w - 4), 4, 2)
                    moteur_masque_saisie_kilometre(
                        win_edit,
                        stdscr,
                        draw_header_fn,
                        id_op_cible,
                        h,
                        w,
                        num_piece_affiche=num_piece_aff,
                        est_creation=False,
                        provenance="BANQUE",
                    )
                    stdscr.clear()
                    sel_cpt.clear()
        elif key in (ord("n"), ord("N")):
            if panneau_actif != 0 or not lignes_rel:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Sélectionnez une ligne de relevé (panneau gauche) pour créer l'écriture correspondante.",
                    est_erreur=True,
                )
            else:
                from modules.comptabilite.journal_data import (
                    chercher_libelle_compte,
                    creer_operation_vide,
                    obtenir_entete_operation,
                    obtenir_mouvements_operation,
                    supprimer_operation_et_mouvements,
                )
                from ui.comptabilite_ui.journal_ecritures import (
                    moteur_masque_saisie_kilometre,
                )

                if exercice_est_cloture(ex_actif):
                    _afficher_message_bas(
                        stdscr,
                        h,
                        f"Saisie interdite : l'exercice {ex_actif} est clôturé.",
                        est_erreur=True,
                    )
                else:
                    lr = lignes_rel[idx_rel]
                    if lr.get("est_rapproche") == 1:
                        _afficher_message_bas(
                            stdscr,
                            h,
                            f"Ligne déjà rapprochée ({lr.get('code_rapprochement') or ''}).",
                            est_erreur=True,
                        )
                        continue

                    compte_b = obtenir_compte_bancaire(id_cb) or {}
                    comptes_lies = compte_b.get("comptes_rattaches") or []
                    if not comptes_lies:
                        _afficher_message_bas(
                            stdscr,
                            h,
                            "Aucun compte comptable (512xx) n'est rattaché à cette banque.",
                            est_erreur=True,
                        )
                    else:
                        cpt_banque = comptes_lies[0]
                        lib_cpt_b = (
                            chercher_libelle_compte(cpt_banque, ex_actif) or "Banque"
                        )
                        date_init = str(lr.get("date_operation") or f"01/01/{ex_actif}")
                        try:
                            dt_chk = datetime.strptime(date_init, "%d/%m/%Y")
                            if dt_chk.year != ex_actif:
                                date_init = (
                                    f"{dt_chk.day:02d}/{dt_chk.month:02d}/{ex_actif}"
                                )
                        except Exception:
                            date_init = f"01/01/{ex_actif}"

                        lib_op_init = (
                            str(lr.get("libelle") or "Opération bancaire")[:80].strip()
                            or "Opération bancaire"
                        )
                        mnt_ofx = round(float(lr.get("montant") or 0.0), 2)
                        deb_b = mnt_ofx if mnt_ofx > 0 else 0.0
                        cred_b = abs(mnt_ofx) if mnt_ofx < 0 else 0.0

                        deb_cp = cred_b
                        cred_cp = deb_b

                        ok_crea, msg_crea, id_op_new = creer_operation_vide(
                            ex_actif, date_init, lib_op_init
                        )
                        if not ok_crea or id_op_new is None:
                            _afficher_message_bas(
                                stdscr, h, msg_crea, est_erreur=True
                            )
                            continue

                        entete_new = obtenir_entete_operation(id_op_new)
                        num_piece_new = (
                            entete_new["num_piece"] if entete_new else id_op_new
                        )

                        lignes_init = [
                            [cpt_banque, deb_b, cred_b, lib_cpt_b, None],
                            ["", deb_cp, cred_cp, "", None],
                        ]

                        win_edit = curses.newwin(
                            max(14, h - 6), max(60, w - 4), 4, 2
                        )
                        moteur_masque_saisie_kilometre(
                            win_edit,
                            stdscr,
                            draw_header_fn,
                            id_op_new,
                            h,
                            w,
                            num_piece_affiche=num_piece_new,
                            est_creation=True,
                            lignes_initiales=lignes_init,
                            provenance="BANQUE",
                        )

                        mvts_check = obtenir_mouvements_operation(id_op_new)
                        if len(mvts_check) < 2:
                            supprimer_operation_et_mouvements(
                                id_op_new, historiser=False
                            )
                        else:
                            id_mvt_b_cree = next(
                                (
                                    m[4]
                                    for m in mvts_check
                                    if str(m[0]).strip() == cpt_banque
                                ),
                                None,
                            )
                            if id_mvt_b_cree:
                                sel_rel.add(lr["id"])
                                sel_cpt.add(id_mvt_b_cree)

                        stdscr.clear()
        elif key == ord(" "):
            if panneau_actif == 0 and lignes_rel:
                lr = lignes_rel[idx_rel]
                if lr["est_rapproche"] == 1:
                    _afficher_message_bas(
                        stdscr,
                        h,
                        f"Déjà rapprochée ({lr['code_rapprochement']}). Utilisez [D] pour annuler.",
                        est_erreur=True,
                    )
                elif lr["id"] in sel_rel:
                    sel_rel.remove(lr["id"])
                else:
                    sel_rel.add(lr["id"])
            elif panneau_actif == 1 and lignes_cpt:
                mc = lignes_cpt[idx_cpt]
                if mc["est_rapproche"] == 1:
                    _afficher_message_bas(
                        stdscr,
                        h,
                        f"Déjà rapprochée ({mc['code_rapprochement']}). Utilisez [D] pour annuler.",
                        est_erreur=True,
                    )
                elif mc["id_mouvement"] in sel_cpt:
                    sel_cpt.remove(mc["id_mouvement"])
                else:
                    sel_cpt.add(mc["id_mouvement"])

        elif key in (ord("a"), ord("A")):
            _executer_assistant_rapprochement_auto(
                stdscr, draw_header_fn, compte_banque, ex_actif
            )
            sel_rel.clear()
            sel_cpt.clear()

        elif key in (ord("r"), ord("R")):
            est_interne_manuel = not sel_rel and len(sel_cpt) >= 2
            if (not sel_rel or not sel_cpt) and not est_interne_manuel:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Pointez au moins une ligne relevé ET une écriture comptable (ou ≥ 2 écritures internes à 0 €).",
                    est_erreur=True,
                )
                continue
            ok, msg, _ = valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=list(sel_rel),
                ids_mouvements=list(sel_cpt),
                type_rapprochement="MANUEL",
                annee=ex_actif,
            )
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            if ok:
                sel_rel.clear()
                sel_cpt.clear()
        elif key in (ord("x"), ord("X")):
            if not sel_rel or not sel_cpt:
                _afficher_message_bas(
                    stdscr,
                    h,
                    "Pointez au moins une ligne relevé ET une écriture comptable pour forcer.",
                    est_erreur=True,
                )
                continue
            if exercice_est_cloture(ex_actif):
                _afficher_message_bas(
                    stdscr,
                    h,
                    f"REFUS : L'exercice {ex_actif} est clôturé.",
                    est_erreur=True,
                )
                continue
            win_f = curses.newwin(7, 64, max(2, h // 2 - 3), max(2, (w - 64) // 2))
            win_f.box()
            win_f.addstr(
                1,
                2,
                f" FORCER RAPPROCHEMENT (Écart : {ecart_sel:+.2f} EUR) ",
                curses.color_pair(5) | curses.A_BOLD,
            )
            win_f.addstr(3, 2, "Motif / Commentaire :")
            motif = _saisir_champ_popup(win_f, 4, 2, 58, "Rapprochement forcé")
            ok, msg, _ = valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=list(sel_rel),
                ids_mouvements=list(sel_cpt),
                type_rapprochement="FORCE",
                commentaire=motif,
                annee=ex_actif,
            )
            _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
            if ok:
                sel_rel.clear()
                sel_cpt.clear()
        elif key in (ord("d"), ord("D")):
            defaut_code = ""
            if panneau_actif == 0 and lignes_rel:
                defaut_code = lignes_rel[idx_rel].get("code_rapprochement") or ""
            elif panneau_actif == 1 and lignes_cpt:
                defaut_code = lignes_cpt[idx_cpt].get("code_rapprochement") or ""

            win_d_pop = curses.newwin(5, 48, max(2, h // 2 - 2), max(2, (w - 48) // 2))
            win_d_pop.box()
            win_d_pop.addstr(1, 2, "Code lot à dé-rapprocher (ex: R0001) :")
            code_lot = _saisir_champ_popup(win_d_pop, 2, 2, 12, defaut_code)
            if code_lot:
                ok, msg = derapprocher_lot(
                    id_cb, code_lot.strip().upper(), annee=ex_actif
                )
                _afficher_message_bas(stdscr, h, msg, est_erreur=not ok)
                if ok:
                    sel_rel.clear()
                    sel_cpt.clear()
