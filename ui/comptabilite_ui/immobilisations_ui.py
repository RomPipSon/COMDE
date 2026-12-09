"""Écran Curses scindé (code IMO) de gestion des immobilisations corporelles et plans d'amortissement."""

import curses
from datetime import date
from decimal import Decimal

import core.session as session
from core.bdd import exercice_est_cloture
from modules.comptabilite.immobilisations_data import (
    basculer_statut_anterieur_ligne,
    controler_concordance_actif,
    creer_immobilisation,
    executer_sortie_immobilisation,
    lister_immobilisations,
    lister_plan_amortissement,
    mettre_a_jour_plan_amortissement,
    modifier_immobilisation,
    preparer_sortie_immobilisation,
    recalculer_plan_pcg_immobilisation,
    resoudre_comptes_amortissement,
    supprimer_immobilisation,
)
from modules.comptabilite.journal_data import chercher_libelle_compte
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import (
    afficher_message_bas,
    confirmer_action_popup,
    safe_addstr,
    saisir_date_intelligente,
    saisir_texte_utf8,
    selectionner_compte_depuis_plan,
)
from utils.montants import (
    ZERO_DECIMAL,
    arrondir_decimal,
    sont_equilibres,
)


def _formulaire_immobilisation(
    stdscr,
    draw_header_fn,
    ex_actif: int,
    immo_existante: dict | None = None,
    valeurs_pre_remplies: dict | None = None,
) -> dict | None:
    """Formulaire modal de création ou modification d'une immobilisation corporelle."""
    est_modif = immo_existante is not None
    pre = valeurs_pre_remplies or {}
    verrou_financier = bool(
        est_modif and int(immo_existante.get("nb_lignes_comptabilisees", 0)) > 0
    )

    champs = [
        {
            "cle": "libelle",
            "label": "1. Libellé du bien              : ",
            "val": (
                str(immo_existante["libelle"])
                if est_modif
                else str(pre.get("libelle") or "")
            ),
            "max": 45,
            "verrou": False,
        },
        {
            "cle": "id_compte_immo",
            "label": "2. Compte immo (21xxx)          : ",
            "val": (
                str(immo_existante["id_compte_immo"])
                if est_modif
                else str(pre.get("id_compte_immo") or "21830")
            ),
            "max": 25,
            "verrou": verrou_financier,
        },
        {
            "cle": "date_acquisition",
            "label": "3. Date acquisition (JJ/MM/AAAA): ",
            "val": (
                str(immo_existante["date_acquisition"])
                if est_modif
                else str(
                    pre.get("date_acquisition")
                    or date(ex_actif, 1, 1).strftime("%d/%m/%Y")
                )
            ),
            "max": 10,
            "verrou": verrou_financier,
        },
        {
            "cle": "valeur_origine",
            "label": "4. Valeur d'acquisition (€)     : ",
            "val": (
                f"{float(immo_existante['valeur_origine']):.2f}"
                if est_modif
                else (
                    f"{float(pre['valeur_origine']):.2f}"
                    if pre.get("valeur_origine") is not None
                    else ""
                )
            ),
            "max": 14,
            "verrou": verrou_financier,
        },
        {
            "cle": "duree_annees",
            "label": "5. Durée (ans, 0 = Non amort.)  : ",
            "val": str(immo_existante["duree_annees"]) if est_modif else "5",
            "max": 3,
            "verrou": verrou_financier,
        },
        {
            "cle": "commentaire",
            "label": "6. Commentaire (optionnel)      : ",
            "val": str(immo_existante.get("commentaire") or "") if est_modif else "",
            "max": 60,
            "verrou": False,
        },
    ]

    focus = 0
    msg_err = ""
    titre = (
        f"MODIFIER L'IMMOBILISATION #{immo_existante['id_immo']}"
        if est_modif
        else "NOUVELLE IMMOBILISATION CORPORELLE"
    )

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "IMO", titre)

        if verrou_financier:
            safe_addstr(
                stdscr,
                4,
                4,
                "Info : des annuités sont déjà comptabilisées -> seuls Libellé et Commentaire sont modifiables.",
                curses.color_pair(4) | curses.A_BOLD,
            )

        y = 6
        for idx, ch in enumerate(champs):
            label = ch["label"]
            val_aff = ch["val"] if ch["val"] else "(vide)"
            if ch["cle"] == "id_compte_immo" and ch["val"].strip():
                lib_cpt = chercher_libelle_compte(ch["val"].strip(), ex_actif)
                if lib_cpt:
                    val_aff = f"{ch['val'].strip()} — {lib_cpt}"
            if ch["verrou"]:
                attr_l = curses.A_DIM
                attr_v = curses.A_DIM
            elif idx == focus:
                attr_l = curses.color_pair(3) | curses.A_BOLD
                attr_v = curses.color_pair(2) | curses.A_BOLD
            else:
                attr_l = curses.color_pair(3)
                attr_v = curses.color_pair(1)

            safe_addstr(stdscr, y, 4, label, attr_l)
            prefixe = "> " if idx == focus else "  "
            suffixe = " <" if idx == focus else "  "
            safe_addstr(
                stdscr,
                y,
                4 + len(label),
                f"{prefixe}{val_aff}{suffixe}"[: max(10, w - 6 - len(label))],
                attr_v,
            )
            y += 2

        # Aperçu du mapping XML (compte 28xxx & 68xxx) en temps réel
        c_immo_courant = champs[1]["val"].strip()
        try:
            c_amort_prev, c_dot_prev = resoudre_comptes_amortissement(c_immo_courant)
            info_map = (
                f"Mapping XML actif : {c_immo_courant}  -->  Amortissement : {c_amort_prev}  |  Dotation : {c_dot_prev}"
            )
            attr_map = curses.color_pair(3) | curses.A_BOLD
        except ValueError:
            info_map = "Mapping XML : saisissez un compte d'immobilisation corporelle 21xxx (5 chiffres)."
            attr_map = curses.color_pair(4)
        safe_addstr(stdscr, y + 1, 4, info_map[: max(10, w - 8)], attr_map)

        if msg_err:
            safe_addstr(
                stdscr,
                h - 4,
                4,
                f"Erreur : {msg_err}"[: max(10, w - 8)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ  [ENTRÉE] Éditer (vide/partiel = Plan)  [S] Valider  [Q/ÉCHAP] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return None
        elif key == curses.KEY_UP:
            focus = (focus - 1) % len(champs)
            msg_err = ""
        elif key == curses.KEY_DOWN:
            focus = (focus + 1) % len(champs)
            msg_err = ""
        elif key in (10, curses.KEY_ENTER):
            ch = champs[focus]
            if ch["verrou"]:
                msg_err = "Champ verrouillé (annuité déjà comptabilisée)."
                continue
            y_edit = 6 + focus * 2
            x_edit = 4 + len(ch["label"]) + 2
            if ch["cle"] == "date_acquisition":
                nouvelle = saisir_date_intelligente(
                    stdscr, y_edit, x_edit, ch["val"]
                )
            elif ch["cle"] == "id_compte_immo":
                nouvelle = saisir_texte_utf8(
                    stdscr,
                    y_edit,
                    x_edit,
                    min(ch["max"], max(10, w - x_edit - 4)),
                    ch["val"],
                    retourner_none_si_echap=True,
                )
                if nouvelle is not None:
                    s_clean = nouvelle.strip()
                    # Même logique que le journal : si vide, partiel (<5 chiffres) ou texte,
                    # ouverture directe du sélecteur de plan de comptes partagé.
                    if s_clean == "" or len(s_clean) < 5 or not s_clean.isdigit():
                        filtre_sel = "" if s_clean in ("", "21") else s_clean
                        sel = selectionner_compte_depuis_plan(
                            stdscr,
                            draw_header_fn,
                            filtre_sel,
                            prefixe_obligatoire="21",
                        )
                        nouvelle = sel if sel else None
            else:
                nouvelle = saisir_texte_utf8(
                    stdscr,
                    y_edit,
                    x_edit,
                    min(ch["max"], max(10, w - x_edit - 4)),
                    ch["val"],
                    retourner_none_si_echap=True,
                )
            if nouvelle is not None:
                ch["val"] = nouvelle.strip()
                msg_err = ""
                if focus < len(champs) - 1:
                    focus += 1
        elif key in (ord("s"), ord("S")):
            # Validation rapide avant retour
            lib = champs[0]["val"].strip()
            c_immo = champs[1]["val"].strip()
            d_acq = champs[2]["val"].strip()
            val_str = champs[3]["val"].strip().replace(",", ".").replace(" ", "")
            dur_str = champs[4]["val"].strip()
            comm = champs[5]["val"].strip()

            if not lib:
                msg_err = "Le libellé est obligatoire."
                focus = 0
                continue
            if len(c_immo) != 5 or not c_immo.isdigit() or not c_immo.startswith("21"):
                msg_err = "Le compte doit être un compte 21xxx à 5 chiffres."
                focus = 1
                continue
            try:
                val_dec = arrondir_decimal(val_str)
                if val_dec <= ZERO_DECIMAL:
                    raise ValueError()
            except Exception:
                msg_err = "Montant invalide (nombre positif attendu)."
                focus = 3
                continue
            try:
                duree_int = int(dur_str)
                if duree_int < 0 or duree_int > 100:
                    raise ValueError()
            except Exception:
                msg_err = "Durée invalide (entier entre 0 = non amortissable et 100 ans)."
                focus = 4
                continue

            return {
                "libelle": lib,
                "id_compte_immo": c_immo,
                "date_acquisition": d_acq,
                "valeur_origine": float(val_dec),
                "duree_annees": duree_int,
                "commentaire": comm,
            }


def _editeur_plan_amortissement(
    stdscr, draw_header_fn, immo: dict, plan_initial: list[dict]
) -> bool:
    """Éditeur interactif du plan d'amortissement avec contrôle temps réel Somme == Valeur d'origine."""
    val_origine = arrondir_decimal(immo["valeur_origine"])
    lignes = [
        {
            "id_ligne": l["id_ligne"],
            "annee_exercice": int(l["annee_exercice"]),
            "montant_annuite": arrondir_decimal(l["montant_annuite"]),
            "statut": l["statut"],
            "num_piece": l.get("num_piece"),
            "verrou": (
                l["statut"] == "COMPTABILISE"
                or exercice_est_cloture(int(l["annee_exercice"]))
            ),
        }
        for l in plan_initial
    ]

    focus = 0
    scroll = 0
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "IMO",
            f"ÉDITION DU PLAN D'AMORTISSEMENT — {immo['libelle'][:35]}",
        )

        # Calcul temps réel des cumuls, VNC et écart
        somme = ZERO_DECIMAL
        cumuls: list[Decimal] = []
        vncs: list[Decimal] = []
        for l in lignes:
            somme = arrondir_decimal(somme + l["montant_annuite"])
            cumuls.append(somme)
            vncs.append(arrondir_decimal(val_origine - somme))
        ecart = arrondir_decimal(somme - val_origine)
        est_eq = sont_equilibres(somme, val_origine)

        info_top = (
            f"Bien : {immo['libelle']} ({immo['id_compte_immo']} -> {immo['id_compte_amort']})  |  "
            f"Valeur : {val_origine:.2f} €  |  Durée : {immo['duree_annees']} an(s)"
        )
        safe_addstr(stdscr, 4, 2, info_top[: max(10, w - 4)], curses.color_pair(3) | curses.A_BOLD)

        entete = (
            f" {'EXERCICE':<10} | {'ANNUITÉ (€)':>14} | {'CUMUL (€)':>14} | "
            f"{'VNC FIN (€)':>14} | {'STATUT':<16} | {'VERROU':<10}"
        )
        safe_addstr(
            stdscr,
            6,
            2,
            entete[: max(10, w - 4)],
            curses.color_pair(3) | curses.A_UNDERLINE,
        )

        max_rows = max(3, h - 13)
        if focus < scroll:
            scroll = focus
        elif focus >= scroll + max_rows:
            scroll = focus - max_rows + 1

        for idx in range(scroll, min(scroll + max_rows, len(lignes))):
            l = lignes[idx]
            y = 7 + (idx - scroll)
            verrou_txt = "Verrouillé" if l["verrou"] else "Éditable"
            ligne_txt = (
                f" {l['annee_exercice']:<10} | {l['montant_annuite']:>14.2f} | "
                f"{cumuls[idx]:>14.2f} | {vncs[idx]:>14.2f} | "
                f"{l['statut']:<16} | {verrou_txt:<10}"
            )
            if idx == focus:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif l["verrou"]:
                attr = curses.A_DIM
            else:
                attr = curses.color_pair(1)
            safe_addstr(stdscr, y, 2, ligne_txt[: max(10, w - 4)], attr)

        # Barre de contrôle d'équilibre
        if est_eq:
            ctrl_txt = (
                f"Contrôle : Somme = {somme:.2f} €  ==  Valeur = {val_origine:.2f} €   [ÉQUILIBRÉ]"
            )
            ctrl_attr = curses.color_pair(2) | curses.A_BOLD
        else:
            ctrl_txt = (
                f"Contrôle : Somme = {somme:.2f} €  !=  Valeur = {val_origine:.2f} €   "
                f"[ÉCART : {ecart:+.2f} € — enregistrement bloqué]"
            )
            ctrl_attr = curses.color_pair(5) | curses.A_BOLD
        safe_addstr(stdscr, h - 5, 2, ctrl_txt[: max(10, w - 4)], ctrl_attr)

        if msg_err:
            safe_addstr(
                stdscr,
                h - 4,
                2,
                f"Erreur : {msg_err}"[: max(10, w - 4)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Ligne  [ENTRÉE] Modifier annuité  [C] Solde auto sur ligne  [S] Enregistrer  [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return False
        elif key == curses.KEY_UP and focus > 0:
            focus -= 1
            msg_err = ""
        elif key == curses.KEY_DOWN and focus < len(lignes) - 1:
            focus += 1
            msg_err = ""
        elif key in (10, curses.KEY_ENTER):
            l = lignes[focus]
            if l["verrou"]:
                msg_err = f"Annuité {l['annee_exercice']} verrouillée (comptabilisée ou exercice clôturé)."
                continue
            y_edit = 7 + (focus - scroll)
            saisie = saisir_texte_utf8(
                stdscr,
                y_edit,
                16,
                14,
                f"{l['montant_annuite']:.2f}",
                retourner_none_si_echap=True,
            )
            if saisie is not None:
                try:
                    nouv = arrondir_decimal(saisie.replace(",", ".").replace(" ", ""))
                    if nouv < ZERO_DECIMAL:
                        msg_err = "Un amortissement ne peut pas être négatif."
                    else:
                        l["montant_annuite"] = nouv
                        msg_err = ""
                except Exception:
                    msg_err = "Montant invalide."
        elif key in (ord("c"), ord("C")):
            # Ajuste la ligne active avec le reliquat exact pour équilibrer le plan
            l = lignes[focus]
            if l["verrou"]:
                msg_err = f"Annuité {l['annee_exercice']} verrouillée."
                continue
            cible = arrondir_decimal(l["montant_annuite"] - ecart)
            if cible < ZERO_DECIMAL:
                msg_err = "Impossible d'ajuster cette ligne (le résultat serait négatif)."
            else:
                l["montant_annuite"] = cible
                msg_err = ""
        elif key in (ord("s"), ord("S")):
            if not est_eq:
                msg_err = f"Enregistrement refusé : ajustez les annuités (écart de {ecart:+.2f} €)."
                continue
            montants_map = {
                l["annee_exercice"]: l["montant_annuite"] for l in lignes
            }
            ok, msg = mettre_a_jour_plan_amortissement(immo["id_immo"], montants_map)
            if ok:
                return True
            msg_err = msg


def _assistant_sortie_immobilisation(
    stdscr, draw_header_fn, immo: dict, ex_actif: int
) -> tuple[bool, str]:
    """Assistant modal de sortie en cours d'année (cession ou mise au rebut)."""
    if immo.get("statut") == "SORTI":
        return False, f"Cette immobilisation est déjà sortie ({immo.get('date_sortie')})."

    today = session.obtenir_date_du_jour()
    date_sortie = (
        today.strftime("%d/%m/%Y")
        if today.year == ex_actif
        else date(ex_actif, 12, 31).strftime("%d/%m/%Y")
    )
    motif = "REBUT"
    focus = 0  # 0 = Date sortie, 1 = Motif
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "IMO",
            f"SORTIE D'IMMOBILISATION — {immo['libelle'][:35]}",
        )

        safe_addstr(
            stdscr,
            4,
            4,
            f"Bien : {immo['libelle']} ({immo['id_compte_immo']} / {immo['id_compte_amort']})  |  "
            f"Acquis le : {immo['date_acquisition']}  |  Valeur : {immo['valeur_origine']:.2f} €",
            curses.color_pair(3) | curses.A_BOLD,
        )

        attr_d = curses.color_pair(2) | curses.A_BOLD if focus == 0 else curses.color_pair(1)
        attr_m = curses.color_pair(2) | curses.A_BOLD if focus == 1 else curses.color_pair(1)
        safe_addstr(stdscr, 6, 4, "1. Date de sortie (JJ/MM/AAAA) : ", curses.color_pair(3))
        safe_addstr(
            stdscr,
            6,
            37,
            f"{'> ' if focus == 0 else '  '}{date_sortie}{' <' if focus == 0 else '  '}",
            attr_d,
        )
        motif_lib = "CESSION (vente)" if motif == "CESSION" else "REBUT (mise au rebut / destruction)"
        safe_addstr(stdscr, 8, 4, "2. Motif de sortie             : ", curses.color_pair(3))
        safe_addstr(
            stdscr,
            8,
            37,
            f"{'> ' if focus == 1 else '  '}{motif_lib}{' <' if focus == 1 else '  '}"[: max(10, w - 40)],
            attr_m,
        )

        ok_p, msg_p, prep = preparer_sortie_immobilisation(
            immo["id_immo"], date_sortie, motif
        )
        y = 10
        if not ok_p or not prep:
            safe_addstr(
                stdscr,
                y,
                4,
                f"Aperçu impossible : {msg_p}"[: max(10, w - 6)],
                curses.color_pair(5) | curses.A_BOLD,
            )
        else:
            safe_addstr(
                stdscr,
                y,
                4,
                f"Prorata complémentaire : {prep['dotation_complementaire']:.2f} €  |  "
                f"Amort. cumulés : {prep['amort_cumule_final']:.2f} €  |  "
                f"VNC sortie (67500) : {prep['vnc_residuelle']:.2f} €",
                curses.color_pair(4) | curses.A_BOLD,
            )
            y += 2
            if prep["lignes_dotation"]:
                safe_addstr(
                    stdscr,
                    y,
                    4,
                    f"Pièce 1 — Dotation complémentaire ({prep['date_sortie']}) :",
                    curses.color_pair(3) | curses.A_UNDERLINE,
                )
                y += 1
                for l in prep["lignes_dotation"]:
                    if y < h - 6:
                        safe_addstr(
                            stdscr,
                            y,
                            6,
                            f"{l['id_compte']} {l['libelle_compte'][:32]:<32}  D:{l['debit']:>10.2f}  C:{l['credit']:>10.2f}"[: max(10, w - 8)],
                            curses.color_pair(1),
                        )
                        y += 1
                y += 1

            safe_addstr(
                stdscr,
                y,
                4,
                f"Pièce {'2' if prep['lignes_dotation'] else '1'} — Sortie du bilan ({prep['date_sortie']}) :",
                curses.color_pair(3) | curses.A_UNDERLINE,
            )
            y += 1
            for l in prep["lignes_sortie"]:
                if y < h - 5:
                    safe_addstr(
                        stdscr,
                        y,
                        6,
                        f"{l['id_compte']} {l['libelle_compte'][:32]:<32}  D:{l['debit']:>10.2f}  C:{l['credit']:>10.2f}"[: max(10, w - 8)],
                        curses.color_pair(1),
                    )
                    y += 1

            if motif == "CESSION" and y < h - 4:
                safe_addstr(
                    stdscr,
                    y + 1,
                    4,
                    "Note cession : saisissez l'encaissement du prix de vente au Journal (Débit 512xx / Crédit 77500).",
                    curses.color_pair(3),
                )

            if prep["comptes_manquants"]:
                safe_addstr(
                    stdscr,
                    h - 4,
                    4,
                    f"Compte(s) manquant(s) au plan {prep['annee_sortie']} : {', '.join(prep['comptes_manquants'])}",
                    curses.color_pair(5) | curses.A_BOLD,
                )

        if msg_err:
            safe_addstr(
                stdscr,
                h - 4,
                4,
                f"Erreur : {msg_err}"[: max(10, w - 8)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Champ  [ENTRÉE] Modifier/Basculer  [V] Valider et comptabiliser la sortie  [Q] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return False, "Sortie annulée."
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            focus = 1 - focus
        elif key in (10, curses.KEY_ENTER, ord(" ")):
            if focus == 0:
                nouv = saisir_date_intelligente(stdscr, 6, 39, date_sortie)
                if nouv is not None:
                    date_sortie = nouv.strip()
            else:
                motif = "CESSION" if motif == "REBUT" else "REBUT"
        elif key in (ord("v"), ord("V")):
            if not ok_p or not prep:
                msg_err = msg_p
                continue
            if confirmer_action_popup(
                stdscr,
                f"Confirmer la sortie définitive de '{immo['libelle']}' au {date_sortie} ?",
            ):
                ok_exec, msg_exec, _ = executer_sortie_immobilisation(
                    immo["id_immo"], date_sortie, motif
                )
                if ok_exec:
                    return True, msg_exec
                msg_err = msg_exec


def _ecran_concordance_actif(stdscr, draw_header_fn, ex_actif: int) -> None:
    """Écran modal de contrôle de concordance entre le registre IMO et la Balance (21xxx & 28xxx)."""
    rapport = controler_concordance_actif(ex_actif)
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "IMO",
            f"CONCORDANCE REGISTRE ACTIF <-> COMPTABILITÉ (Exercice {ex_actif})",
        )

        statut_gl = (
            "[CONFORME — Écart 0,00 €]"
            if rapport["est_conforme_global"]
            else "[ÉCART DÉTECTÉ — Vérifiez vos saisies 21xxx / 28xxx]"
        )
        safe_addstr(
            stdscr,
            4,
            2,
            f"Statut global à fin {ex_actif} : {statut_gl}"[: max(10, w - 4)],
            (curses.color_pair(2) if rapport["est_conforme_global"] else curses.color_pair(5))
            | curses.A_BOLD,
        )

        entete = (
            f" {'COMPTE':<7} | {'LIBELLÉ':<28} | {'REGISTRE IMO':>13} | "
            f"{'COMPTABILITÉ':>13} | {'ÉCART (€)':>11} | {'STATUT':<8}"
        )
        y = 6
        safe_addstr(
            stdscr, y, 2, "1. IMMOBILISATIONS BRUTES (21xxx)", curses.color_pair(4) | curses.A_BOLD
        )
        y += 1
        safe_addstr(
            stdscr, y, 2, entete[: max(10, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE
        )
        y += 1

        if not rapport["lignes_21"]:
            safe_addstr(stdscr, y, 4, "(Aucun compte 21xxx actif)", curses.A_DIM)
            y += 1
        else:
            for l in rapport["lignes_21"]:
                if y >= h - 8:
                    break
                st = "OK" if l["est_conforme"] else "ÉCART"
                txt = (
                    f" {l['id_compte']:<7} | {l['libelle'][:28]:<28} | "
                    f"{l['montant_imo']:>13.2f} | {l['montant_compta']:>13.2f} | "
                    f"{l['ecart']:>+11.2f} | {st:<8}"
                )
                attr = curses.color_pair(1) if l["est_conforme"] else (curses.color_pair(5) | curses.A_BOLD)
                safe_addstr(stdscr, y, 2, txt[: max(10, w - 4)], attr)
                y += 1

        tot21 = (
            f" {'TOTAL21':<7} | {'Total Immobilisations brutes':<28} | "
            f"{rapport['total_imo_21']:>13.2f} | {rapport['total_compta_21']:>13.2f} | "
            f"{rapport['ecart_21']:>+11.2f} |"
        )
        safe_addstr(stdscr, y, 2, tot21[: max(10, w - 4)], curses.color_pair(4) | curses.A_BOLD)
        y += 2

        if y < h - 5:
            safe_addstr(
                stdscr, y, 2, "2. AMORTISSEMENTS CUMULÉS (28xxx)", curses.color_pair(4) | curses.A_BOLD
            )
            y += 1
            safe_addstr(
                stdscr, y, 2, entete[: max(10, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE
            )
            y += 1
            if not rapport["lignes_28"]:
                safe_addstr(stdscr, y, 4, "(Aucun amortissement cumulé)", curses.A_DIM)
                y += 1
            else:
                for l in rapport["lignes_28"]:
                    if y >= h - 4:
                        break
                    st = "OK" if l["est_conforme"] else "ÉCART"
                    txt = (
                        f" {l['id_compte']:<7} | {l['libelle'][:28]:<28} | "
                        f"{l['montant_imo']:>13.2f} | {l['montant_compta']:>13.2f} | "
                        f"{l['ecart']:>+11.2f} | {st:<8}"
                    )
                    attr = curses.color_pair(1) if l["est_conforme"] else (curses.color_pair(5) | curses.A_BOLD)
                    safe_addstr(stdscr, y, 2, txt[: max(10, w - 4)], attr)
                    y += 1
            if y < h - 3:
                tot28 = (
                    f" {'TOTAL28':<7} | {'Total Amortissements cumulés':<28} | "
                    f"{rapport['total_imo_28']:>13.2f} | {rapport['total_compta_28']:>13.2f} | "
                    f"{rapport['ecart_28']:>+11.2f} |"
                )
                safe_addstr(stdscr, y, 2, tot28[: max(10, w - 4)], curses.color_pair(4) | curses.A_BOLD)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [Q / ENTRÉE / ÉCHAP] Retour à la gestion des immobilisations",
            curses.A_DIM,
        )
        stdscr.refresh()
        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27, 10, curses.KEY_ENTER):
            return


def ouvrir_creation_immo_depuis_journal(
    stdscr, draw_header_fn, acquisition: dict
) -> bool:
    """Ouvre directement le formulaire de création IMO pré-rempli depuis une écriture du Journal."""
    ex_actif = session.obtenir_exercice_actif()
    donnees = _formulaire_immobilisation(
        stdscr,
        draw_header_fn,
        ex_actif,
        valeurs_pre_remplies=acquisition,
    )
    if not donnees:
        return False
    ok, msg, _ = creer_immobilisation(
        **donnees,
        id_op_acquisition=acquisition.get("id_op_acquisition"),
    )
    afficher_message_bas(stdscr, msg, erreur=not ok)
    return ok


TRIS_IMMOBILISATIONS: list[tuple[str, str, str, bool]] = [
    ("id", "ID", "Numéro ID (ordre d'inventaire)", False),
    ("compte", "Compte 21xxx", "Compte 21xxx (regroupé par famille d'actif)", False),
    ("date", "Date acquis.", "Date d'acquisition (chronologique)", True),
    ("valeur", "Valeur brut", "Valeur d'acquisition brute (€)", True),
    ("vnc", "VNC", "Valeur Nette Comptable actuelle (€)", True),
    ("statut", "Statut", "Statut (ACTIF -> AMORTI -> SORTI)", False),
    ("libelle", "Libellé", "Libellé / Enseigne (A -> Z)", False),
]

_ORDRE_STATUT_IMMO = {"ACTIF": 0, "AMORTI": 1, "SORTI": 2}


def _cle_date_fr(date_str: str | None) -> tuple[int, int, int]:
    """Convertit 'JJ/MM/AAAA' en tuple triable (AAAA, MM, JJ)."""
    s = str(date_str or "").strip()
    if len(s) == 10 and s[2] == "/" and s[5] == "/":
        try:
            return (int(s[6:10]), int(s[3:5]), int(s[0:2]))
        except ValueError:
            pass
    return (0, 0, 0)


def trier_immobilisations(
    immos: list[dict], cle_tri: str = "id", desc: bool = False
) -> list[dict]:
    """Trie une liste d'immobilisations selon l'un des 7 critères métier."""
    if cle_tri == "compte":
        key_fn = lambda im: (str(im.get("id_compte_immo") or ""), int(im["id_immo"]))
    elif cle_tri == "date":
        key_fn = lambda im: (_cle_date_fr(im.get("date_acquisition")), int(im["id_immo"]))
    elif cle_tri == "valeur":
        key_fn = lambda im: (float(im.get("valeur_origine") or 0.0), int(im["id_immo"]))
    elif cle_tri == "vnc":
        key_fn = lambda im: (float(im.get("vnc_actuelle") or 0.0), int(im["id_immo"]))
    elif cle_tri == "statut":
        key_fn = lambda im: (
            _ORDRE_STATUT_IMMO.get(str(im.get("statut") or ""), 9),
            int(im["id_immo"]),
        )
    elif cle_tri == "libelle":
        key_fn = lambda im: (str(im.get("libelle") or "").lower(), int(im["id_immo"]))
    else:
        key_fn = lambda im: int(im["id_immo"])

    return sorted(immos, key=key_fn, reverse=bool(desc))


def _popup_tri_immobilisations(
    stdscr, cle_courante: str, desc_courant: bool
) -> tuple[str, bool] | None:
    """Pop-up de sélection du tri des immobilisations avec bascule sens ↑/↓."""
    h, w = stdscr.getmaxyx()
    h_pop = min(h - 2, 14)
    w_pop = min(w - 4, 68)
    y0 = max(1, (h - h_pop) // 2)
    x0 = max(2, (w - w_pop) // 2)

    idx = next(
        (i for i, t in enumerate(TRIS_IMMOBILISATIONS) if t[0] == cle_courante),
        0,
    )
    desc = bool(desc_courant)
    win = curses.newwin(h_pop, w_pop, y0, x0)
    win.keypad(True)

    while True:
        win.clear()
        win.box()
        safe_addstr(
            win,
            0,
            2,
            " TRIER LES IMMOBILISATIONS ",
            curses.color_pair(3) | curses.A_BOLD,
        )

        for i, (code, _, lib_long, _) in enumerate(TRIS_IMMOBILISATIONS):
            est_sel = i == idx
            fleche = (" ↓" if desc else " ↑") if est_sel else ""
            marq = "*" if code == cle_courante else " "
            txt = f" {marq} {i + 1}. {lib_long}{fleche}"
            attr = (
                curses.color_pair(2) | curses.A_BOLD
                if est_sel
                else curses.color_pair(1)
            )
            safe_addstr(win, 2 + i, 2, txt[: w_pop - 4].ljust(w_pop - 4), attr)

        sens_txt = "Décroissant (↓)" if desc else "Croissant (↑)"
        safe_addstr(
            win,
            h_pop - 4,
            2,
            f"Sens actuel ([ESPACE] inverser) : {sens_txt}"[: w_pop - 4],
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(
            win,
            h_pop - 2,
            2,
            "[↑/↓] Critère  [1-7] Rapide  [ESPACE] ↑/↓  [ENTRÉE] OK  [ÉCHAP] Annuler"[: w_pop - 4],
            curses.A_DIM,
        )
        win.refresh()

        k = win.getch()
        if k in (27, ord("q"), ord("Q")):
            return None
        elif k == curses.KEY_UP:
            idx = (idx - 1) % len(TRIS_IMMOBILISATIONS)
            desc = TRIS_IMMOBILISATIONS[idx][3]
        elif k == curses.KEY_DOWN:
            idx = (idx + 1) % len(TRIS_IMMOBILISATIONS)
            desc = TRIS_IMMOBILISATIONS[idx][3]
        elif k == ord(" "):
            desc = not desc
        elif ord("1") <= k <= ord(str(len(TRIS_IMMOBILISATIONS))):
            i_num = k - ord("1")
            code_num, _, _, desc_def = TRIS_IMMOBILISATIONS[i_num]
            if code_num == cle_courante:
                return code_num, not desc_courant
            return code_num, desc_def
        elif k in (10, 13, curses.KEY_ENTER):
            return TRIS_IMMOBILISATIONS[idx][0], desc


def afficher_immobilisations_corporelles(stdscr, draw_header_fn):
    """Écran Curses scindé (IMO) : immobilisations corporelles en haut, plan d'amortissement en bas."""
    curses.curs_set(0)
    zone_focus = 0  # 0 = Haut (Immobilisations), 1 = Bas (Plan d'amortissement)
    idx_immo = 0
    scroll_immo = 0
    idx_plan = 0
    scroll_plan = 0
    cle_tri = "id"
    tri_desc = False
    msg_info = ""
    msg_est_erreur = False

    while True:
        ex_actif = session.obtenir_exercice_actif()
        immos = trier_immobilisations(lister_immobilisations(), cle_tri, tri_desc)
        if idx_immo >= len(immos):
            idx_immo = max(0, len(immos) - 1)

        immo_sel = immos[idx_immo] if immos else None
        plan = lister_plan_amortissement(immo_sel["id_immo"]) if immo_sel else []
        if idx_plan >= len(plan):
            idx_plan = max(0, len(plan) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr,
            "IMO",
            f"GESTION DE L'ACTIF — IMMOBILISATIONS CORPORELLES (Exercice {ex_actif})",
        )

        # Découpage vertical (Haut = ~45 %, Bas = ~55 %)
        y_haut = 4
        h_dispo = max(12, h - 7)
        h_haut = max(6, h_dispo // 2)
        y_bas = y_haut + h_haut
        h_bas = max(6, h_dispo - h_haut)

        # ==================== PANNEAU HAUT : IMMOBILISATIONS ====================
        win_h = stdscr.subwin(h_haut, max(20, w - 4), y_haut, 2)
        win_h.box()
        lib_tri_court = next(
            (t[1] for t in TRIS_IMMOBILISATIONS if t[0] == cle_tri), "ID"
        )
        fleche_tri = "↓" if tri_desc else "↑"
        titre_h = f" IMMOBILISATIONS CORPORELLES ({len(immos)}) [Tri : {lib_tri_court} {fleche_tri}] "
        attr_th = (
            curses.color_pair(2) | curses.A_BOLD
            if zone_focus == 0
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(win_h, 0, 2, titre_h, attr_th)

        w_in = max(20, w - 8)
        col_lib = max(14, w_in - 68)
        hdr_h = (
            f" {'ID':>3} {'21xxx':<6} {'28xxx':<6} {'ACQUIS.':<10} "
            f"{'LIBELLÉ':<{col_lib}} {'VALEUR':>10} {'DUR':>4} {'VNC':>10} {'STATUT':<7}"
        )
        safe_addstr(
            win_h, 1, 1, hdr_h[:w_in], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_rows_h = max(1, h_haut - 3)
        if idx_immo < scroll_immo:
            scroll_immo = idx_immo
        elif idx_immo >= scroll_immo + max_rows_h:
            scroll_immo = idx_immo - max_rows_h + 1

        if not immos:
            safe_addstr(
                win_h,
                2,
                2,
                "Aucune immobilisation enregistrée. Appuyez sur [N] pour en créer une.",
                curses.A_DIM,
            )
        else:
            for i in range(scroll_immo, min(scroll_immo + max_rows_h, len(immos))):
                im = immos[i]
                row_y = 2 + (i - scroll_immo)
                dur_txt = "N/A" if int(im["duree_annees"]) == 0 else f"{im['duree_annees']}a"
                ligne = (
                    f" {im['id_immo']:>3} {im['id_compte_immo']:<6} {im['id_compte_amort']:<6} "
                    f"{im['date_acquisition']:<10} {im['libelle'][:col_lib]:<{col_lib}} "
                    f"{im['valeur_origine']:>10.2f} {dur_txt:>4} "
                    f"{im['vnc_actuelle']:>10.2f} {im['statut']:<7}"
                )
                if i == idx_immo:
                    attr = (
                        curses.color_pair(2) | curses.A_BOLD
                        if zone_focus == 0
                        else curses.color_pair(4) | curses.A_BOLD
                    )
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win_h, row_y, 1, ligne[:w_in], attr)

        # ==================== PANNEAU BAS : PLAN D'AMORTISSEMENT ====================
        win_b = stdscr.subwin(h_bas, max(20, w - 4), y_bas, 2)
        win_b.box()
        titre_b = (
            f" PLAN D'AMORTISSEMENT — {immo_sel['libelle'][:32]} (PCG prorata 360j) "
            if immo_sel
            else " PLAN D'AMORTISSEMENT "
        )
        attr_tb = (
            curses.color_pair(2) | curses.A_BOLD
            if zone_focus == 1
            else curses.color_pair(4) | curses.A_BOLD
        )
        safe_addstr(win_b, 0, 2, titre_b[: max(15, w - 10)], attr_tb)

        hdr_b = (
            f" {'EXERCICE':<9} | {'BASE (€)':>11} | {'ANNUITÉ (€)':>11} | "
            f"{'CUMUL (€)':>11} | {'VNC FIN (€)':>11} | {'STATUT':<15} | {'PIÈCE':<8}"
        )
        safe_addstr(
            win_b, 1, 1, hdr_b[:w_in], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_rows_b = max(1, h_bas - 4)
        if idx_plan < scroll_plan:
            scroll_plan = idx_plan
        elif idx_plan >= scroll_plan + max_rows_b:
            scroll_plan = idx_plan - max_rows_b + 1

        if not plan:
            if immo_sel and int(immo_sel["duree_annees"]) == 0:
                msg_vide = (
                    f"Bien non amortissable (durée = 0 an) — VNC permanente : {immo_sel['valeur_origine']:.2f} €"
                    if immo_sel.get("statut") != "SORTI"
                    else f"Bien non amortissable sorti le {immo_sel.get('date_sortie') or '-'} (VNC sortie 67500 : {immo_sel.get('vnc_sortie', 0.0):.2f} €)."
                )
            else:
                msg_vide = "Sélectionnez une immobilisation pour afficher son plan d'amortissement."
            safe_addstr(win_b, 2, 2, msg_vide[:w_in], curses.A_DIM)
        else:
            somme_plan = ZERO_DECIMAL
            for j in range(scroll_plan, min(scroll_plan + max_rows_b, len(plan))):
                lp = plan[j]
                row_y = 2 + (j - scroll_plan)
                piece_str = f"#{lp['num_piece']}" if lp.get("num_piece") else "-"
                marque_man = "*" if lp.get("est_manuel") else " "
                ligne_b = (
                    f" {lp['annee_exercice']:<9} | {lp['base_amortissable']:>11.2f} | "
                    f"{lp['montant_annuite']:>10.2f}{marque_man}| "
                    f"{lp['amort_cumule']:>11.2f} | {lp['vnc_fin']:>11.2f} | "
                    f"{lp['statut']:<15} | {piece_str:<8}"
                )
                if j == idx_plan and zone_focus == 1:
                    attr = curses.color_pair(2) | curses.A_BOLD
                elif lp["statut"] == "COMPTABILISE":
                    attr = curses.color_pair(3)
                elif lp["statut"] in ("ANTERIEUR", "ANNULE"):
                    attr = curses.A_DIM
                elif int(lp["annee_exercice"]) == ex_actif:
                    attr = curses.color_pair(4) | curses.A_BOLD
                else:
                    attr = curses.color_pair(1)
                safe_addstr(win_b, row_y, 1, ligne_b[:w_in], attr)

            for lp in plan:
                if lp["statut"] != "ANNULE":
                    somme_plan = arrondir_decimal(
                        somme_plan + arrondir_decimal(lp["montant_annuite"])
                    )
            val_ref = arrondir_decimal(immo_sel["valeur_origine"])
            if immo_sel.get("statut") == "SORTI":
                vnc_s = arrondir_decimal(immo_sel.get("vnc_sortie") or 0.0)
                total_sortie = arrondir_decimal(somme_plan + vnc_s)
                eq_ok = sont_equilibres(total_sortie, val_ref)
                pied_b = (
                    f" Amorti : {somme_plan:.2f} € + VNC sortie (67500) : {vnc_s:.2f} € "
                    f"= {total_sortie:.2f} € / {val_ref:.2f} €  [SORTI le {immo_sel.get('date_sortie') or '-'}]"
                )
            else:
                eq_ok = sont_equilibres(somme_plan, val_ref)
                pied_b = (
                    f" Total plan : {somme_plan:.2f} € / Valeur : {val_ref:.2f} € "
                    f"{'[ÉQUILIBRÉ]' if eq_ok else '[ÉCART !]'}   (* = modifié manuellement)"
                )
            safe_addstr(
                win_b,
                h_bas - 2,
                1,
                pied_b[:w_in],
                (curses.color_pair(2) if eq_ok else curses.color_pair(5)) | curses.A_BOLD,
            )

        # ==================== BARRE DE STATUT & AIDE ====================
        if msg_info:
            safe_addstr(
                stdscr,
                h - 3,
                2,
                msg_info[: max(10, w - 4)],
                (curses.color_pair(5) if msg_est_erreur else curses.color_pair(4))
                | curses.A_BOLD,
            )

        if zone_focus == 0:
            aide_barre = (
                " [TAB] Plan  [N] Nouv.  [M] Modif.  [T] Trier  [X] Sortir  [S] Suppr.  "
                "[E] Plan  [C] Concordance  [?] Aide  [Q] Retour"
            )
        else:
            aide_barre = (
                " [TAB] Liste  [E/ENTRÉE] Éditer plan  [R] Recalcul PCG  "
                "[A] Antérieur  [C] Concordance  [?] Aide  [Q] Retour"
            )
        safe_addstr(stdscr, h - 2, 2, aide_barre[: max(10, w - 4)], curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        msg_info = ""
        msg_est_erreur = False

        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == ord("?"):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
        elif key == 9:  # TAB
            zone_focus = 1 - zone_focus
        elif key == curses.KEY_UP:
            if zone_focus == 0 and idx_immo > 0:
                idx_immo -= 1
                idx_plan = 0
                scroll_plan = 0
            elif zone_focus == 1 and idx_plan > 0:
                idx_plan -= 1
        elif key == curses.KEY_DOWN:
            if zone_focus == 0 and idx_immo < len(immos) - 1:
                idx_immo += 1
                idx_plan = 0
                scroll_plan = 0
            elif zone_focus == 1 and idx_plan < len(plan) - 1:
                idx_plan += 1
        elif key in (ord("t"), ord("T")):
            res_tri = _popup_tri_immobilisations(stdscr, cle_tri, tri_desc)
            if res_tri is not None:
                id_courant = immo_sel["id_immo"] if immo_sel else None
                cle_tri, tri_desc = res_tri
                if id_courant is not None:
                    immos_tries = trier_immobilisations(
                        lister_immobilisations(), cle_tri, tri_desc
                    )
                    idx_immo = next(
                        (i for i, it in enumerate(immos_tries) if it["id_immo"] == id_courant),
                        0,
                    )
        elif key in (ord("n"), ord("N")):
            donnees = _formulaire_immobilisation(stdscr, draw_header_fn, ex_actif)
            if donnees:
                ok, msg, _ = creer_immobilisation(**donnees)
                msg_info = msg
                msg_est_erreur = not ok
                if ok:
                    idx_immo = 0
                    idx_plan = 0
        elif key in (ord("m"), ord("M")) and immo_sel:
            donnees = _formulaire_immobilisation(
                stdscr, draw_header_fn, ex_actif, immo_existante=immo_sel
            )
            if donnees:
                ok, msg = modifier_immobilisation(immo_sel["id_immo"], **donnees)
                msg_info = msg
                msg_est_erreur = not ok
        elif key in (ord("c"), ord("C")):
            _ecran_concordance_actif(stdscr, draw_header_fn, ex_actif)
        elif key in (ord("x"), ord("X")) and immo_sel:
            ok_s, msg_s = _assistant_sortie_immobilisation(
                stdscr, draw_header_fn, immo_sel, ex_actif
            )
            msg_info = msg_s
            msg_est_erreur = not ok_s
        elif key in (ord("s"), ord("S")) and immo_sel:
            if confirmer_action_popup(
                stdscr,
                f"Supprimer l'immobilisation '{immo_sel['libelle']}' ?",
            ):
                ok, msg = supprimer_immobilisation(immo_sel["id_immo"])
                msg_info = msg
                msg_est_erreur = not ok
        elif (
            key in (ord("e"), ord("E"))
            or (key in (10, curses.KEY_ENTER) and zone_focus == 1)
        ) and immo_sel and plan:
            if _editeur_plan_amortissement(stdscr, draw_header_fn, immo_sel, plan):
                msg_info = "Plan d'amortissement mis à jour."
                msg_est_erreur = False
        elif key in (ord("r"), ord("R")) and immo_sel:
            if confirmer_action_popup(
                stdscr,
                f"Recalculer le plan PCG de '{immo_sel['libelle']}' (écrase les retouches manuelles) ?",
            ):
                ok, msg = recalculer_plan_pcg_immobilisation(immo_sel["id_immo"])
                msg_info = msg
                msg_est_erreur = not ok
        elif key in (ord("a"), ord("A")) and zone_focus == 1 and plan:
            lp = plan[idx_plan]
            ok, msg = basculer_statut_anterieur_ligne(lp["id_ligne"])
            msg_info = msg
            msg_est_erreur = not ok
