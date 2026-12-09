"""Écrans Curses : Authentification au démarrage, Gestion des utilisateurs (USR) & Journal d'audit (AUD)."""

import curses

import core.session as session
from modules.utilisateurs.utilisateurs_data import (
    LOGIN_ADMIN,
    MAX_LONGUEUR_IDENTIFIANT,
    authentifier_utilisateur,
    basculer_actif_utilisateur,
    changer_mot_de_passe,
    compter_utilisateurs,
    creer_utilisateur,
    enregistrer_audit,
    est_administrateur,
    lister_journal_audit,
    lister_utilisateurs,
    supprimer_utilisateur,
    tenter_connexion_auto_admin,
)
from ui.aide_ui import afficher_guide_utilisateur
from ui.composants_ui import (
    confirmer_action_popup,
    safe_addstr,
    saisir_texte_utf8,
)


def _formulaire_nouvel_utilisateur(
    stdscr,
    draw_header_fn,
    premier_lancement: bool = False,
) -> tuple[bool, str, str]:
    """Formulaire de création d'utilisateur (login + mdp + confirmation, max 10 car.).

    Au premier lancement (ou après reset usine), le login est imposé sur 'admin'.
    Retourne (ok, login, message).
    """
    champs = [
        {
            "cle": "login",
            "label": "1. Login (1 à 10 car.)        : ",
            "val": LOGIN_ADMIN if premier_lancement else "",
            "masquer": False,
            "verrouille": premier_lancement,
        },
        {
            "cle": "mdp",
            "label": "2. Mot de passe (1 à 10 car.) : ",
            "val": "",
            "masquer": True,
            "verrouille": False,
        },
        {
            "cle": "conf",
            "label": "3. Confirmer le mot de passe  : ",
            "val": "",
            "masquer": True,
            "verrouille": False,
        },
    ]
    indices_editables = [i for i, ch in enumerate(champs) if not ch["verrouille"]]
    focus = indices_editables[0]
    msg_err = ""
    titre = (
        "PREMIÈRE UTILISATION — CRÉATION DU COMPTE ADMIN"
        if premier_lancement
        else "NOUVEL UTILISATEUR"
    )

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "USR", titre)

        if premier_lancement:
            safe_addstr(
                stdscr,
                4,
                4,
                f"Aucun utilisateur n'est enregistré. Créez le compte administrateur '{LOGIN_ADMIN}' :",
                curses.color_pair(4) | curses.A_BOLD,
            )
            safe_addstr(
                stdscr,
                5,
                4,
                f"(Seul '{LOGIN_ADMIN}' aura accès aux fonctions Debug — mot de passe : 1 à {MAX_LONGUEUR_IDENTIFIANT} car.)",
                curses.color_pair(3),
            )

        y = 7
        for idx, ch in enumerate(champs):
            if ch["verrouille"]:
                val_aff = f"{ch['val']} (compte administrateur — fixe)"
                attr_l = curses.color_pair(3)
                attr_v = curses.color_pair(4) | curses.A_BOLD
                safe_addstr(stdscr, y, 4, ch["label"], attr_l)
                safe_addstr(stdscr, y, 4 + len(ch["label"]), f"  {val_aff}", attr_v)
            else:
                val_aff = ("*" * len(ch["val"])) if ch["masquer"] else ch["val"]
                if not val_aff:
                    val_aff = "(vide)"
                attr_l = curses.color_pair(3) | (curses.A_BOLD if idx == focus else 0)
                attr_v = (
                    curses.color_pair(2) | curses.A_BOLD
                    if idx == focus
                    else curses.color_pair(1)
                )
                safe_addstr(stdscr, y, 4, ch["label"], attr_l)
                pref = "> " if idx == focus else "  "
                suff = " <" if idx == focus else "  "
                safe_addstr(
                    stdscr, y, 4 + len(ch["label"]), f"{pref}{val_aff}{suff}", attr_v
                )
            y += 2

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
            " [↑/↓] Champ   [ENTRÉE] Saisir   [V] Valider   [Q/ÉCHAP] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return False, "", "Annulé."
        elif key == curses.KEY_UP:
            pos = indices_editables.index(focus)
            focus = indices_editables[(pos - 1) % len(indices_editables)]
        elif key in (curses.KEY_DOWN, 9):
            pos = indices_editables.index(focus)
            focus = indices_editables[(pos + 1) % len(indices_editables)]
        elif key in (10, 13, curses.KEY_ENTER):
            ch = champs[focus]
            y_edit = 7 + focus * 2
            x_edit = 4 + len(ch["label"]) + 2
            saisie = saisir_texte_utf8(
                stdscr,
                y_edit,
                x_edit,
                MAX_LONGUEUR_IDENTIFIANT,
                ch["val"],
                retourner_none_si_echap=True,
                masquer=ch["masquer"],
            )
            if saisie is not None:
                ch["val"] = saisie
                pos = indices_editables.index(focus)
                if pos < len(indices_editables) - 1:
                    focus = indices_editables[pos + 1]
                else:
                    # Validation directe si tous les champs éditables sont remplis
                    key = ord("v")
        if key in (ord("v"), ord("V")):
            login = LOGIN_ADMIN if premier_lancement else champs[0]["val"]
            mdp = champs[1]["val"]
            conf = champs[2]["val"]
            if not login or len(login) > MAX_LONGUEUR_IDENTIFIANT:
                msg_err = f"Login obligatoire (1 à {MAX_LONGUEUR_IDENTIFIANT} caractères)."
                focus = indices_editables[0]
                continue
            if not mdp or len(mdp) > MAX_LONGUEUR_IDENTIFIANT:
                msg_err = f"Mot de passe obligatoire (1 à {MAX_LONGUEUR_IDENTIFIANT} caractères)."
                focus = 1
                continue
            if mdp != conf:
                msg_err = "La confirmation ne correspond pas au mot de passe."
                champs[2]["val"] = ""
                focus = 2
                continue

            if premier_lancement:
                session.definir_utilisateur_actif(login)
            ok, msg, _ = creer_utilisateur(login, mdp)
            if ok:
                return True, login, msg
            msg_err = msg


def ecran_authentification_demarrage(stdscr, draw_header_fn) -> bool:
    """Écran de connexion obligatoire au démarrage (ou création du compte 'admin' si base vide)."""
    curses.curs_set(0)

    # Cas 1 : aucun utilisateur en base (1er lancement ou après Reset usine) -> création de 'admin'
    if compter_utilisateurs() == 0:
        ok, login, _ = _formulaire_nouvel_utilisateur(
            stdscr, draw_header_fn, premier_lancement=True
        )
        if not ok:
            return False
        session.definir_utilisateur_actif(login)
        enregistrer_audit(
            "CONNEXION",
            "CONNEXION",
            f"Première connexion ({login})",
            utilisateur=login,
        )
        return True

    # Cas 1b : connexion automatique admin autorisée en environnement DEV/TEST
    ok_auto, _ = tenter_connexion_auto_admin()
    if ok_auto:
        return True

    # Cas 2 : écran de connexion avec liste déroulante des utilisateurs actifs + mot de passe
    users = lister_utilisateurs(actifs_uniquement=True)
    if not users:
        users = lister_utilisateurs()
    logins = [u["login"] for u in users]

    idx_user = 0
    mdp_val = ""
    focus = 0  # 0 = Utilisateur (liste déroulante), 1 = Mot de passe
    liste_ouverte = False
    idx_survol = 0
    scroll_liste = 0
    msg_err = ""

    label_user = "1. Utilisateur  : "
    label_mdp = "2. Mot de passe : "
    largeur_boite = MAX_LONGUEUR_IDENTIFIANT + 6  # ex. "[ admin      ▼ ]"

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "LOG", "CONNEXION UTILISATEUR")

        safe_addstr(
            stdscr,
            5,
            4,
            "Sélectionnez votre compte utilisateur puis saisissez votre mot de passe :",
            curses.color_pair(4) | curses.A_BOLD,
        )

        # Champ 1 : Liste déroulante Utilisateur (y = 8)
        login_courant = logins[idx_user]
        fleche = "▲" if liste_ouverte else "▼"
        boite_user = f"[ {login_courant:<{MAX_LONGUEUR_IDENTIFIANT}} {fleche} ]"
        attr_l0 = curses.color_pair(3) | (curses.A_BOLD if focus == 0 else 0)
        attr_v0 = (
            curses.color_pair(2) | curses.A_BOLD
            if focus == 0
            else curses.color_pair(1)
        )
        safe_addstr(stdscr, 8, 4, label_user, attr_l0)
        pref0 = "> " if focus == 0 else "  "
        suff0 = " <" if focus == 0 else "  "
        safe_addstr(
            stdscr, 8, 4 + len(label_user), f"{pref0}{boite_user}{suff0}", attr_v0
        )

        # Champ 2 : Mot de passe (y = 10 si liste fermée ; décalé si liste ouverte)
        max_visibles = min(len(logins), max(3, h - 15))
        if liste_ouverte:
            if idx_survol < scroll_liste:
                scroll_liste = idx_survol
            elif idx_survol >= scroll_liste + max_visibles:
                scroll_liste = idx_survol - max_visibles + 1

            x_drop = 4 + len(label_user) + 2
            y_drop = 9
            safe_addstr(
                stdscr,
                y_drop,
                x_drop,
                "┌" + "─" * (largeur_boite - 2) + "┐",
                curses.color_pair(3),
            )
            for i_vis in range(max_visibles):
                idx_item = scroll_liste + i_vis
                nom_item = logins[idx_item]
                indicateur = " "
                if i_vis == 0 and scroll_liste > 0:
                    indicateur = "▲"
                elif (
                    i_vis == max_visibles - 1
                    and scroll_liste + max_visibles < len(logins)
                ):
                    indicateur = "▼"
                ligne_item = f" {nom_item:<{MAX_LONGUEUR_IDENTIFIANT}} {indicateur} "
                attr_item = (
                    curses.color_pair(2) | curses.A_BOLD
                    if idx_item == idx_survol
                    else curses.color_pair(1)
                )
                safe_addstr(stdscr, y_drop + 1 + i_vis, x_drop, "│", curses.color_pair(3))
                safe_addstr(stdscr, y_drop + 1 + i_vis, x_drop + 1, ligne_item, attr_item)
                safe_addstr(
                    stdscr,
                    y_drop + 1 + i_vis,
                    x_drop + largeur_boite - 1,
                    "│",
                    curses.color_pair(3),
                )
            safe_addstr(
                stdscr,
                y_drop + 1 + max_visibles,
                x_drop,
                "└" + "─" * (largeur_boite - 2) + "┘",
                curses.color_pair(3),
            )
            y_mdp = y_drop + max_visibles + 3
        else:
            y_mdp = 10

        val_mdp_aff = ("*" * len(mdp_val)) if mdp_val else "(vide)"
        attr_l1 = curses.color_pair(3) | (curses.A_BOLD if focus == 1 and not liste_ouverte else 0)
        attr_v1 = (
            curses.color_pair(2) | curses.A_BOLD
            if focus == 1 and not liste_ouverte
            else curses.color_pair(1)
        )
        if y_mdp < h - 4:
            safe_addstr(stdscr, y_mdp, 4, label_mdp, attr_l1)
            pref1 = "> " if (focus == 1 and not liste_ouverte) else "  "
            suff1 = " <" if (focus == 1 and not liste_ouverte) else "  "
            safe_addstr(
                stdscr, y_mdp, 4 + len(label_mdp), f"{pref1}{val_mdp_aff}{suff1}", attr_v1
            )

        if msg_err:
            safe_addstr(
                stdscr,
                h - 4,
                4,
                f"Erreur : {msg_err}"[: max(10, w - 8)],
                curses.color_pair(5) | curses.A_BOLD,
            )

        if liste_ouverte:
            barre_aide = (
                " [↑/↓] Choisir un utilisateur   [ENTRÉE] Sélectionner   [ÉCHAP] Fermer la liste"
            )
        elif focus == 0:
            barre_aide = (
                " [ENTRÉE/ESPACE] Ouvrir liste   [←/→] Changer   [↑/↓] Champ   [V] Se connecter   [Q/ÉCHAP] Quitter"
            )
        else:
            barre_aide = (
                " [ENTRÉE] Saisir mot de passe   [↑/↓] Champ   [V] Se connecter   [Q/ÉCHAP] Quitter"
            )
        safe_addstr(stdscr, h - 2, 2, barre_aide[: max(10, w - 4)], curses.A_DIM)
        stdscr.refresh()

        key = stdscr.getch()
        msg_err = ""

        # Gestion des touches lorsque la liste déroulante est ouverte
        if liste_ouverte:
            if key in (27, ord("q"), ord("Q")):
                liste_ouverte = False
            elif key == curses.KEY_UP:
                idx_survol = (idx_survol - 1) % len(logins)
            elif key == curses.KEY_DOWN:
                idx_survol = (idx_survol + 1) % len(logins)
            elif key in (10, 13, curses.KEY_ENTER):
                if idx_survol != idx_user:
                    mdp_val = ""
                idx_user = idx_survol
                liste_ouverte = False
                focus = 1
            continue

        # Gestion des touches sur le formulaire principal
        if key in (ord("q"), ord("Q"), 27):
            return False
        elif key in (curses.KEY_UP, curses.KEY_DOWN, 9):
            focus = 1 - focus
        elif focus == 0 and key == curses.KEY_LEFT:
            idx_user = (idx_user - 1) % len(logins)
            mdp_val = ""
        elif focus == 0 and key == curses.KEY_RIGHT:
            idx_user = (idx_user + 1) % len(logins)
            mdp_val = ""
        elif focus == 0 and key in (10, 13, curses.KEY_ENTER, ord(" ")):
            idx_survol = idx_user
            liste_ouverte = True
        elif focus == 1 and key in (10, 13, curses.KEY_ENTER):
            x_edit = 4 + len(label_mdp) + 2
            saisie = saisir_texte_utf8(
                stdscr,
                y_mdp,
                x_edit,
                MAX_LONGUEUR_IDENTIFIANT,
                mdp_val,
                retourner_none_si_echap=True,
                masquer=True,
            )
            if saisie is not None:
                mdp_val = saisie
                key = ord("v")

        if key in (ord("v"), ord("V")):
            ok, msg, user_info = authentifier_utilisateur(
                logins[idx_user], mdp_val
            )
            if ok and user_info:
                session.definir_utilisateur_actif(user_info["login"])
                return True
            msg_err = msg
            mdp_val = ""
            focus = 1


def _formulaire_changer_mdp(stdscr, draw_header_fn, user: dict) -> tuple[bool, str]:
    """Formulaire de changement de mot de passe d'un utilisateur."""
    champs = [
        {"label": "1. Nouveau mot de passe (1 à 10 car.) : ", "val": ""},
        {"label": "2. Confirmer le mot de passe          : ", "val": ""},
    ]
    focus = 0
    msg_err = ""

    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(
            stdscr, "USR", f"CHANGER LE MOT DE PASSE — {user['login']}"
        )

        y = 6
        for idx, ch in enumerate(champs):
            val_aff = "*" * len(ch["val"]) if ch["val"] else "(vide)"
            attr_v = (
                curses.color_pair(2) | curses.A_BOLD
                if idx == focus
                else curses.color_pair(1)
            )
            safe_addstr(stdscr, y, 4, ch["label"], curses.color_pair(3))
            pref = "> " if idx == focus else "  "
            suff = " <" if idx == focus else "  "
            safe_addstr(stdscr, y, 4 + len(ch["label"]), f"{pref}{val_aff}{suff}", attr_v)
            y += 2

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
            " [↑/↓] Champ   [ENTRÉE] Saisir   [V] Valider   [Q/ÉCHAP] Annuler",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        msg_err = ""
        if key in (ord("q"), ord("Q"), 27):
            return False, "Annulé."
        elif key in (curses.KEY_UP, curses.KEY_DOWN, 9):
            focus = 1 - focus
        elif key in (10, curses.KEY_ENTER):
            ch = champs[focus]
            y_edit = 6 + focus * 2
            x_edit = 4 + len(ch["label"]) + 2
            saisie = saisir_texte_utf8(
                stdscr,
                y_edit,
                x_edit,
                MAX_LONGUEUR_IDENTIFIANT,
                ch["val"],
                retourner_none_si_echap=True,
                masquer=True,
            )
            if saisie is not None:
                ch["val"] = saisie
                if focus == 0:
                    focus = 1
                else:
                    key = ord("v")
        if key in (ord("v"), ord("V")):
            mdp = champs[0]["val"]
            conf = champs[1]["val"]
            if not mdp or len(mdp) > MAX_LONGUEUR_IDENTIFIANT:
                msg_err = f"Mot de passe obligatoire (1 à {MAX_LONGUEUR_IDENTIFIANT} caractères)."
                focus = 0
                continue
            if mdp != conf:
                msg_err = "La confirmation ne correspond pas."
                champs[1]["val"] = ""
                focus = 1
                continue
            return changer_mot_de_passe(int(user["id_utilisateur"]), mdp)


def afficher_gestion_utilisateurs(stdscr, draw_header_fn):
    """Écran Curses (USR) de gestion des comptes utilisateurs (Menu 6.1)."""
    curses.curs_set(0)
    idx_sel = 0
    msg_info = ""
    msg_err = False

    while True:
        users = lister_utilisateurs()
        if idx_sel >= len(users):
            idx_sel = max(0, len(users) - 1)
        user_sel = users[idx_sel] if users else None
        user_courant = session.obtenir_utilisateur_actif()

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "USR", "GESTION DES UTILISATEURS")

        entete = (
            f" {'ID':>3} | {'LOGIN':<12} | {'ACCÈS':<13} | {'STATUT':<10} | "
            f"{'CRÉÉ LE':<20} | {'SESSION':<12}"
        )
        safe_addstr(
            stdscr, 5, 2, entete[: max(10, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_rows = max(3, h - 10)
        for i, u in enumerate(users[:max_rows]):
            y = 6 + i
            acces_str = "Admin (Debug)" if est_administrateur(u["login"]) else "Standard"
            statut_str = "ACTIF" if int(u["actif"]) == 1 else "INACTIF"
            sess_str = "Connecté" if u["login"] == user_courant else ""
            ligne = (
                f" {u['id_utilisateur']:>3} | {u['login']:<12} | {acces_str:<13} | "
                f"{statut_str:<10} | {u['date_creation']:<20} | {sess_str:<12}"
            )
            if i == idx_sel:
                attr = curses.color_pair(2) | curses.A_BOLD
            elif int(u["actif"]) == 0:
                attr = curses.A_DIM
            else:
                attr = curses.color_pair(1)
            safe_addstr(stdscr, y, 2, ligne[: max(10, w - 4)], attr)

        if msg_info:
            safe_addstr(
                stdscr,
                h - 4,
                2,
                msg_info[: max(10, w - 4)],
                (curses.color_pair(5) if msg_err else curses.color_pair(4))
                | curses.A_BOLD,
            )

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [N] Nouveau  [M] Mot de passe  [A] Activer/Désactiver  [S] Supprimer  [?] Aide  [Q] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        msg_info = ""
        msg_err = False

        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == ord("?"):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
        elif key == curses.KEY_UP and idx_sel > 0:
            idx_sel -= 1
        elif key == curses.KEY_DOWN and idx_sel < len(users) - 1:
            idx_sel += 1
        elif key in (ord("n"), ord("N")):
            ok, _, msg = _formulaire_nouvel_utilisateur(
                stdscr, draw_header_fn, premier_lancement=False
            )
            msg_info = msg
            msg_err = not ok
        elif key in (ord("m"), ord("M")) and user_sel:
            ok, msg = _formulaire_changer_mdp(stdscr, draw_header_fn, user_sel)
            msg_info = msg
            msg_err = not ok
        elif key in (ord("a"), ord("A")) and user_sel:
            ok, msg = basculer_actif_utilisateur(
                int(user_sel["id_utilisateur"]), user_courant
            )
            msg_info = msg
            msg_err = not ok
        elif key in (ord("s"), ord("S")) and user_sel:
            if confirmer_action_popup(
                stdscr, f"Supprimer définitivement l'utilisateur '{user_sel['login']}' ?"
            ):
                ok, msg = supprimer_utilisateur(
                    int(user_sel["id_utilisateur"]), user_courant
                )
                msg_info = msg
                msg_err = not ok


def afficher_journal_audit(stdscr, draw_header_fn):
    """Écran Curses (AUD) de consultation du journal d'audit des opérations utilisateurs (Menu 6.2)."""
    curses.curs_set(0)
    filtre_user = ""
    filtre_code = ""
    tous_exercices = False
    idx = 0
    scroll = 0

    while True:
        ex_actif = session.obtenir_exercice_actif()
        lignes = lister_journal_audit(
            filtre_utilisateur=filtre_user,
            filtre_code=filtre_code,
            annee=None if tous_exercices else ex_actif,
            limite=500,
        )
        if idx >= len(lignes):
            idx = max(0, len(lignes) - 1)

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        draw_header_fn(stdscr, "AUD", "JOURNAL D'AUDIT DES ACTIONS UTILISATEURS")

        perim_txt = "Tous les exercices" if tous_exercices else f"Exercice {ex_actif}"
        filtre_aff = (
            f"Périmètre : {perim_txt}  |  User : {filtre_user or 'Tous'}  |  "
            f"Code/Texte : {filtre_code or 'Tous'}  ({len(lignes)} entrée(s))"
        )
        safe_addstr(stdscr, 4, 2, filtre_aff[: max(10, w - 4)], curses.color_pair(4))

        col_det = max(15, w - 70)
        entete = (
            f" {'EXER':<4} | {'CODE':<6} | {'HORODATAGE':<19} | {'USER':<10} | "
            f"{'ACTION':<15} | {'DÉTAILS':<{col_det}}"
        )
        safe_addstr(
            stdscr, 6, 2, entete[: max(10, w - 4)], curses.color_pair(3) | curses.A_UNDERLINE
        )

        max_rows = max(3, h - 10)
        if idx < scroll:
            scroll = idx
        elif idx >= scroll + max_rows:
            scroll = idx - max_rows + 1

        if not lignes:
            safe_addstr(stdscr, 7, 4, "Aucune opération enregistrée dans l'audit.", curses.A_DIM)
        else:
            for i in range(scroll, min(scroll + max_rows, len(lignes))):
                l = lignes[i]
                y = 7 + (i - scroll)
                txt = (
                    f" {l['annee']:<4} | {l['code_op']:<6} | {l['horodatage']:<19} | "
                    f"{l['utilisateur'][:10]:<10} | {l['action'][:15]:<15} | "
                    f"{l['details'][:col_det]:<{col_det}}"
                )
                attr = (
                    curses.color_pair(2) | curses.A_BOLD
                    if i == idx
                    else curses.color_pair(1)
                )
                safe_addstr(stdscr, y, 2, txt[: max(10, w - 4)], attr)

        safe_addstr(
            stdscr,
            h - 2,
            2,
            " [↑/↓] Parcourir  [E] Exer./Tous  [F] Filtrer code (EAA, IAA001)  [U] User  [R] Reset  [?] Aide  [Q] Retour",
            curses.A_DIM,
        )
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), ord("Q"), 27):
            return
        elif key == ord("?"):
            afficher_guide_utilisateur(stdscr, draw_header_fn)
        elif key == curses.KEY_UP and idx > 0:
            idx -= 1
        elif key == curses.KEY_DOWN and idx < len(lignes) - 1:
            idx += 1
        elif key in (ord("e"), ord("E")):
            tous_exercices = not tous_exercices
            idx = 0
            scroll = 0
        elif key in (ord("f"), ord("F")):
            safe_addstr(stdscr, h - 3, 2, "Filtre code / texte : ", curses.color_pair(3))
            s = saisir_texte_utf8(stdscr, h - 3, 24, 20, filtre_code, retourner_none_si_echap=True)
            if s is not None:
                filtre_code = s.strip()
                idx = 0
                scroll = 0
        elif key in (ord("u"), ord("U")):
            safe_addstr(stdscr, h - 3, 2, "Filtre utilisateur  : ", curses.color_pair(3))
            s = saisir_texte_utf8(stdscr, h - 3, 24, 10, filtre_user, retourner_none_si_echap=True)
            if s is not None:
                filtre_user = s.strip()
                idx = 0
                scroll = 0
        elif key in (ord("r"), ord("R")):
            filtre_code = ""
            filtre_user = ""
            idx = 0
            scroll = 0
