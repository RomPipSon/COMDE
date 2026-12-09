# ==============================================================================
# FICHIER : ui/composants_ui.py
# RÔLE    : Boîte à outils Curses transversale (en-têtes, saisies UTF-8,
#           messages, confirmations et sélecteur de comptes comptables).
# ==============================================================================
import curses
from contextlib import contextmanager
from datetime import date, datetime

import core.session as session
from modules.plan_comptable.comptes_data import obtenir_plan_comptes_hierarchique

# Compteur de profondeur pour suspendre les raccourcis globaux pendant une saisie texte
_SAISIE_TEXTE_DEPTH = 0


@contextmanager
def marquer_tableau_bord_actif(win):
    """Indique au wrapper global que l'écran Tableau de bord est actif (pour le toggle ² / F2)."""
    precedent = getattr(win, "_dans_tableau_bord", None)
    if precedent is not None:
        win._dans_tableau_bord = True
    try:
        yield
    finally:
        if precedent is not None:
            win._dans_tableau_bord = precedent


class EcranRaccourciGlobal:
    """Wrapper transparent autour de stdscr interceptant [²]/[F2] (Tableau de bord) et [F1] (Aide) partout."""

    def __init__(self, win, ouvrir_tableau_bord_fn, ouvrir_aide_fn=None):
        self._win = win
        self._ouvrir_tableau_bord_fn = ouvrir_tableau_bord_fn
        self._ouvrir_aide_fn = ouvrir_aide_fn
        self._dans_tableau_bord = False
        self._dans_aide = False

    def __getattr__(self, name):
        return getattr(self._win, name)

    def _est_raccourci_tdb_getch(self, key: int) -> bool:
        if key == curses.KEY_F2:
            return True
        if key == 0xC2:  # 1er octet UTF-8 de '²' (0xC2 0xB2)
            self._win.nodelay(True)
            try:
                b2 = self._win.getch()
            finally:
                self._win.nodelay(False)
            if b2 == 0xB2:
                return True
            if b2 != -1:
                try:
                    curses.ungetch(b2)
                except curses.error:
                    pass
        return False

    def _est_raccourci_tdb_wch(self, key) -> bool:
        return key in ("²", curses.KEY_F2)

    def _est_raccourci_aide(self, key) -> bool:
        return self._ouvrir_aide_fn is not None and key in (curses.KEY_F1, 265)

    def _gerer_toggle_tdb(self):
        if self._dans_tableau_bord:
            return 27  # Échap -> referme le Tableau de bord actif
        self._dans_tableau_bord = True
        try:
            self._ouvrir_tableau_bord_fn(self)
        finally:
            self._dans_tableau_bord = False
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            try:
                self._win.clear()
                self._win.touchwin()
            except curses.error:
                pass
        return curses.KEY_RESIZE

    def _gerer_toggle_aide(self):
        if self._dans_aide:
            return 27  # Échap -> referme le guide d'aide actif
        self._dans_aide = True
        try:
            self._ouvrir_aide_fn(self)
        finally:
            self._dans_aide = False
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            try:
                self._win.clear()
                self._win.touchwin()
            except curses.error:
                pass
        return curses.KEY_RESIZE

    def getch(self, *args, **kwargs):
        key = self._win.getch(*args, **kwargs)
        if _SAISIE_TEXTE_DEPTH == 0:
            if self._est_raccourci_tdb_getch(key):
                return self._gerer_toggle_tdb()
            if self._est_raccourci_aide(key):
                return self._gerer_toggle_aide()
        return key

    def get_wch(self, *args, **kwargs):
        key = self._win.get_wch(*args, **kwargs)
        if _SAISIE_TEXTE_DEPTH == 0:
            if self._est_raccourci_tdb_wch(key):
                return self._gerer_toggle_tdb()
            if self._est_raccourci_aide(key):
                return self._gerer_toggle_aide()
        return key


def safe_addstr(win, y: int, x: int, texte: str, attr: int = 0) -> None:
    """Écrit dans une fenêtre Curses en tronquant proprement sans lever d'erreur."""
    try:
        max_y, max_x = win.getmaxyx()
        if 0 <= y < max_y and 0 <= x < max_x - 1:
            win.addstr(y, x, str(texte)[: max(0, max_x - x - 1)], attr)
    except curses.error:
        pass


def draw_header(stdscr, title_code: str, title_text: str) -> None:
    """Affiche l'en-tête standard COMDE sur les lignes 0 et 2 de l'écran Curses."""
    h, w = stdscr.getmaxyx()
    date_obj = session.obtenir_date_du_jour()
    date_du_jour = date_obj.strftime("%d/%m/%Y")
    date_differe_sys = session.est_date_simulee() and (date_obj != date.today())
    ex_actif = session.obtenir_exercice_actif()
    agent_actif = session.obtenir_utilisateur_actif()
    part_gauche = f"COMDE  {title_code}    EXERCICE: {ex_actif}  |  "
    part_date = (
        f" DATE: {date_du_jour} " if date_differe_sys else f"DATE: {date_du_jour}"
    )
    part_droite = f"  |  AGENT: {agent_actif}  "
    header_line = part_gauche + part_date + part_droite
    if w > 0:
        attr_header = (
            curses.color_pair(3) | curses.A_BOLD
            if curses.has_colors()
            else curses.A_REVERSE
        )
        safe_addstr(stdscr, 0, 0, header_line, attr_header)
        if date_differe_sys:
            attr_date = (
                curses.color_pair(5) | curses.A_BOLD
                if curses.has_colors()
                else curses.A_REVERSE
            )
            safe_addstr(stdscr, 0, len(part_gauche), part_date, attr_date)
        try:
            from core.parametres import obtenir_nom_environnement

            nom_env = obtenir_nom_environnement()
        except Exception:
            nom_env = ""
        if nom_env:
            try:
                from core.version import (
                    BRANCHES_PROD_AUTORISEES,
                    obtenir_branche_git_active,
                )

                branche_git = obtenir_branche_git_active()
            except Exception:
                BRANCHES_PROD_AUTORISEES = ("master", "main")
                branche_git = ""
            env_up = nom_env.upper()
            est_prod = "PROD" in env_up and "PRE" not in env_up
            prod_hors_master = (
                est_prod
                and bool(branche_git)
                and branche_git not in BRANCHES_PROD_AUTORISEES
            )
            if prod_hors_master:
                badge = f" [{env_up} ! {branche_git} != master] "
            else:
                badge = f" [{env_up} | {branche_git}] " if branche_git else f" [{env_up}] "
            if curses.has_colors():
                if prod_hors_master:
                    attr_badge = curses.color_pair(5) | curses.A_BOLD
                elif est_prod:
                    attr_badge = curses.color_pair(2) | curses.A_BOLD
                elif "DEV" in env_up:
                    attr_badge = curses.color_pair(5) | curses.A_BOLD
                else:
                    attr_badge = curses.color_pair(4) | curses.A_BOLD
            else:
                attr_badge = curses.A_REVERSE | curses.A_BOLD
            x_badge = max(len(header_line), w - len(badge) - 1)
            if x_badge < w - 1:
                safe_addstr(stdscr, 0, x_badge, badge, attr_badge)
    title_display = f"T R A N S A C T I O N   {title_text.upper()}"
    if h > 2 and w > 0:
        safe_addstr(
            stdscr,
            2,
            max(0, (w - len(title_display)) // 2),
            title_display,
            curses.A_BOLD,
        )


def afficher_message_bas(
    stdscr,
    h: int | str,
    texte: str | None = None,
    est_erreur: bool = False,
    **kwargs,
) -> None:
    """Affiche un bandeau temporaire en bas d'écran et attend une pression de touche."""
    max_h, max_w = stdscr.getmaxyx()
    if isinstance(h, str):
        msg = h
        err = bool(texte) if texte is not None else kwargs.get("erreur", est_erreur)
        pos_y = max_h - 1
    else:
        msg = str(texte or "")
        err = kwargs.get("erreur", est_erreur)
        pos_y = (h - 1) if (h and isinstance(h, int)) else (max_h - 1)

    try:
        stdscr.move(pos_y, 2)
        stdscr.clrtoeol()
    except curses.error:
        pass

    attr = (
        curses.A_REVERSE | curses.A_BOLD
        if err
        else curses.color_pair(2) | curses.A_BOLD
    )
    safe_addstr(stdscr, pos_y, 2, f" {msg} "[: max(1, max_w - 4)], attr)
    stdscr.refresh()
    stdscr.getch()
    try:
        stdscr.move(pos_y, 2)
        stdscr.clrtoeol()
    except curses.error:
        pass


def saisir_texte_utf8(
    win,
    y: int,
    x: int,
    largeur: int,
    valeur_init: str = "",
    filtre_chars=None,
    retourner_none_si_echap: bool = False,
    masquer: bool = False,
) -> str | None:
    """Saisie de texte Unicode/UTF-8 (avec accents) via get_wch() dans une fenêtre Curses."""
    global _SAISIE_TEXTE_DEPTH
    win.keypad(True)
    curses.curs_set(1)
    curses.noecho()

    init_propre = str(valeur_init or "").replace("\r", " ").replace("\n", " ")
    buffer = init_propre[:largeur]

    _SAISIE_TEXTE_DEPTH += 1
    try:
        while True:
            aff = "*" * len(buffer) if masquer else buffer
            safe_addstr(win, y, x, f"{aff:<{largeur}}"[:largeur], curses.A_REVERSE)
            try:
                win.move(y, x + min(len(buffer), max(0, largeur - 1)))
            except curses.error:
                pass
            win.refresh()

            try:
                key = win.get_wch()
            except curses.error:
                continue

            if key in (27, "\x1b"):
                curses.curs_set(0)
                return None if retourner_none_si_echap else init_propre.strip()
            if key in (10, 13, "\n", "\r", curses.KEY_ENTER):
                curses.curs_set(0)
                return buffer.strip()
            if key in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
                buffer = buffer[:-1]
            elif isinstance(key, str) and key.isprintable() and len(buffer) < largeur:
                autorise = (
                    filtre_chars is None
                    or (callable(filtre_chars) and filtre_chars(key))
                    or (not callable(filtre_chars) and key in filtre_chars)
                )
                if autorise:
                    buffer += key
    finally:
        _SAISIE_TEXTE_DEPTH = max(0, _SAISIE_TEXTE_DEPTH - 1)


def saisir_champ_popup(
    win, y: int, x: int, largeur: int, valeur_init: str = ""
) -> str:
    """Saisie texte UTF-8 dans une fenêtre pop-up ; retourne valeur_init si annulation ou vide."""
    win.touchwin()
    res = saisir_texte_utf8(
        win,
        y,
        x,
        largeur,
        valeur_init=valeur_init,
        retourner_none_si_echap=False,
    )
    return res if res else str(valeur_init or "")


def saisir_texte_popup_modal(
    stdscr,
    titre: str,
    invite: str,
    valeur_init: str = "",
    max_len: int = 45,
) -> str | None:
    """Affiche une boîte de dialogue modale centrée de saisie texte UTF-8 (retourne None si Échap)."""
    h, w = stdscr.getmaxyx()
    win_w = min(max(54, len(invite) + 6, max_len + 8), max(40, w - 4))
    win_h = 7
    win = curses.newwin(
        win_h, win_w, max(1, (h - win_h) // 2), max(1, (w - win_w) // 2)
    )
    win.keypad(True)
    win.box()
    safe_addstr(
        win,
        0,
        2,
        f" {titre.strip()} "[: win_w - 4],
        curses.color_pair(4) | curses.A_BOLD,
    )
    safe_addstr(win, 2, 2, invite[: win_w - 4], curses.color_pair(3))
    safe_addstr(
        win,
        win_h - 2,
        2,
        "[Entrée] Valider   [Échap] Annuler"[: win_w - 4],
        curses.A_DIM,
    )
    win.refresh()
    largeur_saisie = min(max_len, max(10, win_w - 6))
    return saisir_texte_utf8(
        win,
        3,
        2,
        largeur_saisie,
        valeur_init=valeur_init,
        retourner_none_si_echap=True,
    )


def saisir_cellule_grille(
    win, y: int, x: int, largeur: int, filtre_chars=None, valeur_initiale: str = ""
) -> str | None:
    """Saisie UTF-8 dans une cellule de grille ; retourne None si Échap."""
    return saisir_texte_utf8(
        win,
        y,
        x,
        largeur,
        valeur_init=valeur_initiale,
        filtre_chars=filtre_chars,
        retourner_none_si_echap=True,
    )


def confirmer_action_popup(stdscr, question: str) -> bool:
    """Affiche une boîte modale Oui/Non centrée et retourne le choix utilisateur."""
    h, w = stdscr.getmaxyx()
    win_w = min(max(46, len(question) + 8), max(46, w - 4))
    win = curses.newwin(6, win_w, max(2, h // 2 - 3), max(2, (w - win_w) // 2))
    win.box()
    safe_addstr(win, 1, 2, " CONFIRMATION ", curses.color_pair(4) | curses.A_BOLD)
    safe_addstr(win, 2, 2, question[: win_w - 4])
    safe_addstr(win, 4, 2, "[O] Oui / [N] Non", curses.A_DIM)
    win.touchwin()
    win.refresh()
    while True:
        key = stdscr.getch()
        if key in (ord("o"), ord("O"), ord("y"), ord("Y"), 10):
            return True
        if key in (ord("n"), ord("N"), ord("q"), ord("Q"), 27):
            return False


def saisir_date_intelligente(
    win,
    y: int,
    x: int,
    valeur_initiale: str = "",
    autoriser_vide: bool = False,
) -> str | None:
    """Capture une date JJ/MM/AAAA avec pré-remplissage de l'année active (None si Échap, '' si autoriser_vide)."""
    win.keypad(True)
    curses.curs_set(1)
    try:
        win.move(y, x)
    except curses.error:
        pass
    win.refresh()

    buffer = (valeur_initiale or "").strip()[:10]
    annee_actuelle = str(session.obtenir_exercice_actif())

    while True:
        # Écriture bornée à 10 colonnes sans clrtoeol() afin de ne pas effacer le libellé adjacent
        if len(buffer) == 6 and buffer.count("/") == 2:
            safe_addstr(win, y, x, buffer, curses.A_REVERSE)
            safe_addstr(
                win, y, x + 6, annee_actuelle, curses.A_REVERSE | curses.A_DIM
            )
        else:
            safe_addstr(win, y, x, f"{buffer:<10}"[:10], curses.A_REVERSE)

        try:
            win.move(y, x + min(len(buffer), 9))
        except curses.error:
            pass
        win.refresh()

        key = win.getch()
        if key == 27:
            curses.curs_set(0)
            return None
        elif key in (10, 13, curses.KEY_ENTER):
            date_test = buffer.strip()
            if autoriser_vide and date_test == "":
                safe_addstr(win, y, x, " " * 10, curses.color_pair(1))
                win.refresh()
                curses.curs_set(0)
                return ""
            if len(date_test) == 6 and date_test.count("/") == 2:
                date_test += annee_actuelle
            elif len(date_test) == 5 and date_test[2] == "/":
                date_test += "/" + annee_actuelle

            try:
                datetime.strptime(date_test, "%d/%m/%Y")
                buffer = date_test
                safe_addstr(win, y, x, f"{buffer:<10}"[:10], curses.color_pair(1))
                win.refresh()
                break
            except ValueError:
                h_w, w_w = win.getmaxyx()
                err_y = max(0, h_w - 2)
                msg_err = "!! DATE INVALIDE (Format JJ/MM/AAAA requis) !!"
                safe_addstr(
                    win,
                    err_y,
                    2,
                    msg_err[: max(1, w_w - 4)],
                    curses.color_pair(4) | curses.A_REVERSE,
                )
                win.refresh()
                curses.napms(1000)
                if err_y != y:
                    safe_addstr(win, err_y, 2, " " * max(1, w_w - 4), curses.color_pair(1))
                continue

        elif key in (curses.KEY_BACKSPACE, 127, 8):
            if len(buffer) > 0:
                if buffer[-1] == "/":
                    buffer = buffer[:-2]
                else:
                    buffer = buffer[:-1]
        elif chr(key).isdigit() if 0 <= key < 256 else False:
            if len(buffer) < 10:
                buffer += chr(key)
                if len(buffer) in (2, 5):
                    buffer += "/"

    curses.curs_set(0)
    return buffer.strip()


def _premier_index_imputable(comptes) -> int:
    """Retourne l'index du premier compte imputable (5 chiffres, non racine), ou 0."""
    for idx, cpt in enumerate(comptes):
        c_id, _, _, _, _, _, type_racine, *_ = cpt
        if type_racine == 0 and len(str(c_id).strip()) >= 5:
            return idx
    return 0


def selectionner_compte_depuis_plan(
    stdscr,
    draw_header_fn,
    filtre_initial: str = "",
    prefixe_obligatoire: str = "",
    autoriser_racines: bool = False,
) -> str | None:
    """Ouvre l'arbre du plan de comptes avec filtrage direct à la frappe.

    Par défaut, seuls les comptes imputables (5 chiffres) sont sélectionnables.
    Si `autoriser_racines=True`, les classes (1 chiffre) et racines (2 à 4 chiffres)
    peuvent également être validées (ex. consultation agrégée dans le Grand Livre).
    """
    stdscr.keypad(True)
    curses.curs_set(0)
    filtre_str = str(filtre_initial or "")
    prefixe_clean = (prefixe_obligatoire or "").strip()
    current_row = 0
    scroll_offset = 0
    filtre_modifie = bool(filtre_str)

    while True:
        comptes = obtenir_plan_comptes_hierarchique(filtre_str)
        if prefixe_clean:
            comptes = [c for c in comptes if str(c[0]).startswith(prefixe_clean)]

        stdscr.clear()
        h, w = stdscr.getmaxyx()
        titre_sel = (
            "CHOIX DU COMPTE OU DE LA RACINE (GRAND LIVRE)"
            if autoriser_racines
            else "CHOIX DU COMPTE POUR L'IMPUTATION"
        )
        draw_header_fn(stdscr, "SEL", titre_sel)

        max_display_rows = max(1, h - 10)
        if filtre_modifie:
            if autoriser_racines and filtre_str:
                filtre_clean = filtre_str.strip()
                idx_exact = next(
                    (i for i, c in enumerate(comptes) if str(c[0]).strip() == filtre_clean),
                    None,
                )
                current_row = idx_exact if idx_exact is not None else 0
            else:
                current_row = _premier_index_imputable(comptes) if filtre_str else 0
            scroll_offset = 0
            filtre_modifie = False

        if not comptes:
            current_row = 0
            scroll_offset = 0
        else:
            if current_row >= len(comptes):
                current_row = len(comptes) - 1
            if current_row < scroll_offset:
                scroll_offset = current_row
            elif current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1

        # Barre de recherche permanente (filtrage direct à la frappe)
        lbl_rech = " Recherche (N° ou libellé) : "
        safe_addstr(stdscr, 4, 2, lbl_rech, curses.color_pair(4) | curses.A_BOLD)
        champ_aff = f"{filtre_str}_"
        safe_addstr(
            stdscr,
            4,
            2 + len(lbl_rech),
            champ_aff[: max(1, w - len(lbl_rech) - 4)],
            curses.color_pair(1) | curses.A_BOLD,
        )
        if prefixe_clean:
            tag_pref = f" [Préfixe : {prefixe_clean}]"
            x_pref = 2 + len(lbl_rech) + len(champ_aff) + 2
            if x_pref + len(tag_pref) < w - 1:
                safe_addstr(stdscr, 4, x_pref, tag_pref, curses.color_pair(3))

        header_table = f" {'COMPTE':<8} | {'LIBELLE COMPTABLE':<45} | {'TYPE':<8}"
        safe_addstr(
            stdscr, 6, 2, header_table[: w - 3], curses.color_pair(3) | curses.A_UNDERLINE
        )

        if not comptes:
            safe_addstr(
                stdscr,
                8,
                4,
                "Aucun compte ne correspond au filtre.",
                curses.A_DIM,
            )
        else:
            for idx in range(
                scroll_offset, min(scroll_offset + max_display_rows, len(comptes))
            ):
                c_id, _, c_lib, niveau, _, _, type_racine, *_ = comptes[idx]

                indent = "  " * (niveau - 1) + "└── " if niveau > 0 else ""
                statut = (
                    "CLASSE"
                    if niveau == 0
                    else (f"RAC {type_racine}" if type_racine > 0 else "Mouvemt.")
                )
                line_str = (
                    f" {c_id:<8} | {indent + c_lib[: 45 - len(indent)]:<45} | {statut:<8}"
                )
                row_y = 8 + (idx - scroll_offset)

                if row_y < h - 2:
                    attr = (
                        curses.color_pair(2) | curses.A_BOLD
                        if idx == current_row
                        else (curses.color_pair(3) if niveau == 0 else curses.color_pair(1))
                    )
                    safe_addstr(stdscr, row_y, 2, line_str[: w - 3], attr)

        action_echap = "Effacer filtre" if filtre_str else "Annuler"
        safe_addstr(
            stdscr,
            h - 2,
            2,
            f" Taper pour filtrer   [↑/↓] Naviguer   [ENTRÉE] Sélectionner   [ÉCHAP] {action_echap}",
            curses.A_DIM,
        )
        stdscr.refresh()

        try:
            key = stdscr.get_wch()
        except curses.error:
            continue

        if key in (27, "\x1b"):
            if filtre_str:
                filtre_str = ""
                filtre_modifie = True
            else:
                return None
        elif key == curses.KEY_UP and current_row > 0:
            current_row -= 1
            if current_row < scroll_offset:
                scroll_offset = current_row
        elif key == curses.KEY_DOWN and current_row < len(comptes) - 1:
            current_row += 1
            if current_row >= scroll_offset + max_display_rows:
                scroll_offset = current_row - max_display_rows + 1
        elif key == curses.KEY_PPAGE and comptes:
            current_row = max(0, current_row - max_display_rows)
        elif key == curses.KEY_NPAGE and comptes:
            current_row = min(len(comptes) - 1, current_row + max_display_rows)
        elif key in (10, 13, "\n", "\r", curses.KEY_ENTER) and comptes:
            c_id, _, _, _, _, _, type_racine, *_ = comptes[current_row]
            if not autoriser_racines and (type_racine > 0 or len(c_id) < 5):
                continue
            return c_id
        elif key in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
            if filtre_str:
                filtre_str = filtre_str[:-1]
                filtre_modifie = True
        elif isinstance(key, str) and key.isprintable() and len(filtre_str) < 30:
            filtre_str += key
            filtre_modifie = True


def demander_periode_libre_popup(
    stdscr,
    annee: int,
    date_debut_init: str | None = None,
    date_fin_init: str | None = None,
) -> tuple[str, str] | None:
    """Ouvre un pop-up Curses pour saisir une plage de dates libres (JJ/MM/AAAA) dans l'exercice."""
    from utils.periodes import valider_plage_dates_exercice

    h, w = stdscr.getmaxyx()
    pop_h, pop_w = 10, min(62, max(44, w - 4))
    y0 = max(1, (h - pop_h) // 2)
    x0 = max(1, (w - pop_w) // 2)

    d_deb = date_debut_init or f"01/01/{annee}"
    d_fin = date_fin_init or f"31/12/{annee}"
    msg_err = ""

    while True:
        win = curses.newwin(pop_h, pop_w, y0, x0)
        win.box()
        safe_addstr(
            win,
            0,
            2,
            f" PÉRIODE LIBRE — EXERCICE {annee} ",
            curses.color_pair(4) | curses.A_BOLD,
        )
        safe_addstr(win, 2, 2, "Date de début (JJ/MM/AAAA) :")
        safe_addstr(win, 4, 2, "Date de fin   (JJ/MM/AAAA) :")
        safe_addstr(win, 4, 32, f"{d_fin:<10}", curses.A_DIM)
        safe_addstr(
            win,
            pop_h - 2,
            2,
            "[ENTRÉE] Valider   [ÉCHAP] Annuler",
            curses.A_DIM,
        )
        if msg_err:
            safe_addstr(win, 6, 2, msg_err[: pop_w - 4], curses.color_pair(5) | curses.A_BOLD)
        win.refresh()

        saisie_deb = saisir_date_intelligente(win, 2, 32, valeur_initiale=d_deb)
        if saisie_deb is None:
            return None
        d_deb = saisie_deb

        saisie_fin = saisir_date_intelligente(win, 4, 32, valeur_initiale=d_fin)
        if saisie_fin is None:
            return None
        d_fin = saisie_fin

        ok, err = valider_plage_dates_exercice(d_deb, d_fin, annee)
        if ok:
            return d_deb, d_fin
        msg_err = err
