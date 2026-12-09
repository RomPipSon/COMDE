"""Moteur de filtrage avancé et recherche floue pour le Journal comptable."""

import curses
from datetime import date, datetime
from decimal import Decimal

import core.session as session
from utils.montants import arrondir_decimal, vers_decimal


def distance_levenshtein(s1: str, s2: str) -> int:
    """Calcule la distance d'édition de Levenshtein entre deux chaînes (insensible à la casse)."""
    s1, s2 = s1.lower(), s2.lower()
    if len(s1) < len(s2):
        return distance_levenshtein(s2, s1)
    if len(s2) == 0:
        return len(s1)
    row_precedente = range(len(s2) + 1)
    for i, c1 in enumerate(s1):
        row_courante = [i + 1]
        for j, c2 in enumerate(s2):
            insertions = row_precedente[j + 1] + 1
            deletions = row_courante[j] + 1
            substitutions = row_precedente[j] + (c1 != c2)
            row_courante.append(min(insertions, deletions, substitutions))
        row_precedente = row_courante
    return row_precedente[-1]


def match_flou(saisie: str, cible: str, seuil_ratio: float = 0.7) -> bool:
    """Vérifie une correspondance exacte (sous-chaîne) ou floue (Levenshtein >= seuil)."""
    if not saisie:
        return True
    saisie, cible = saisie.strip().lower(), cible.strip().lower()
    if saisie in cible:
        return True
    dist = distance_levenshtein(saisie, cible)
    max_len = max(len(saisie), len(cible))
    if max_len == 0:
        return True
    return (1.0 - (dist / max_len)) >= seuil_ratio


def _parser_decimal_filtre(texte: str) -> Decimal:
    """Convertit une saisie numérique ('120,50', '1 200.00') en Decimal arrondi au centime."""
    propre = str(texte).strip().replace(" ", "").replace("\xa0", "").replace(",", ".")
    return arrondir_decimal(vers_decimal(propre))


def evaluer_plage_numerique(valeur, min_s: str, max_s: str) -> bool:
    """Évalue si `valeur` correspond à la plage [min_s..max_s].

    Règle métier :
      - Si min_s et max_s sont vides -> True.
      - Si UN SEUL (min_s ou max_s) est renseigné -> correspondance EXACTE au centime.
      - Si LES DEUX sont renseignés -> plage inclusive [min..max] (auto-ordonnée).
    """
    s_min = str(min_s or "").strip()
    s_max = str(max_s or "").strip()
    if not s_min and not s_max:
        try:
            _parser_decimal_filtre(valeur)
            return True
        except Exception:
            return False

    try:
        val = _parser_decimal_filtre(valeur)
        if s_min and not s_max:
            cible = _parser_decimal_filtre(s_min)
            return abs(val - cible) < Decimal("0.005")
        if s_max and not s_min:
            cible = _parser_decimal_filtre(s_max)
            return abs(val - cible) < Decimal("0.005")
        b_min = _parser_decimal_filtre(s_min)
        b_max = _parser_decimal_filtre(s_max)
        if b_min > b_max:
            b_min, b_max = b_max, b_min
        return b_min <= val <= b_max
    except Exception:
        return False


def _parser_date_filtre(texte: str, annee_defaut: int | None = None) -> date | None:
    """Parse une date JJ/MM/AAAA ou raccourci JJ/MM (complété par `annee_defaut`)."""
    s = str(texte or "").strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    # Raccourci JJ/MM -> compléter avec l'année de l'exercice actif
    an = int(annee_defaut) if annee_defaut is not None else int(session.obtenir_exercice_actif())
    for sep in ("/", "-"):
        parts = s.split(sep)
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            try:
                return date(an, int(parts[1]), int(parts[0]))
            except ValueError:
                return None
    return None


def evaluer_plage_date(
    date_op: str,
    date_min_s: str,
    date_max_s: str,
    annee_defaut: int | None = None,
) -> bool:
    """Évalue si `date_op` (JJ/MM/AAAA) correspond à la plage [date_min_s..date_max_s].

    Règle métier :
      - Si date_min_s et date_max_s sont vides -> True.
      - Si UN SEUL (date_min_s ou date_max_s) est renseigné -> date EXACTE.
      - Si LES DEUX sont renseignés -> plage inclusive [min..max] (auto-ordonnée).
    """
    s_min = str(date_min_s or "").strip()
    s_max = str(date_max_s or "").strip()
    if not s_min and not s_max:
        return True

    dt_op = _parser_date_filtre(date_op, annee_defaut=annee_defaut)
    if dt_op is None:
        return False

    an_ref = annee_defaut if annee_defaut is not None else dt_op.year
    if s_min and not s_max:
        dt_cible = _parser_date_filtre(s_min, annee_defaut=an_ref)
        return dt_cible is not None and dt_op == dt_cible
    if s_max and not s_min:
        dt_cible = _parser_date_filtre(s_max, annee_defaut=an_ref)
        return dt_cible is not None and dt_op == dt_cible

    dt_min = _parser_date_filtre(s_min, annee_defaut=an_ref)
    dt_max = _parser_date_filtre(s_max, annee_defaut=an_ref)
    if dt_min is None or dt_max is None:
        return False
    if dt_min > dt_max:
        dt_min, dt_max = dt_max, dt_min
    return dt_min <= dt_op <= dt_max


def formulaire_popup_filtrage_avance(
    stdscr, draw_header_fn, filtres_init: dict | None = None
) -> dict | None:
    """Affiche une boîte Pop-up Curses moderne et alignée pour les filtres avancés du Journal."""
    from ui.composants_ui import safe_addstr

    curses.curs_set(1)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = min(19, max(16, h_s - 2)), min(76, max(62, w_s - 4))
    y_pop = max(1, (h_s - h_pop) // 2)
    x_pop = max(1, (w_s - w_pop) // 2)

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)
    win.keypad(True)

    init = filtres_init or {}
    champs = {
        "id_op": str(init.get("id_op", "") or ""),
        "date_min": str(init.get("date_min", "") or ""),
        "date_max": str(init.get("date_max", "") or ""),
        "libelle": str(init.get("libelle", "") or ""),
        "m_global_min": str(init.get("m_global_min", "") or ""),
        "m_global_max": str(init.get("m_global_max", "") or ""),
        "m_debit": str(init.get("m_debit", "") or ""),
        "m_credit": str(init.get("m_credit", "") or ""),
        "date": "",
    }

    ordre_focus = [
        "id_op",
        "date_min",
        "date_max",
        "libelle",
        "m_global_min",
        "m_global_max",
        "m_debit",
        "m_credit",
    ]
    limites = {
        "id_op": 10,
        "date_min": 10,
        "date_max": 10,
        "libelle": 42,
        "m_global_min": 12,
        "m_global_max": 12,
        "m_debit": 12,
        "m_credit": 12,
    }
    focus_idx = 0

    def _dessiner_champ(y: int, x: int, cle: str, largeur: int) -> tuple[int, int]:
        est_actif = ordre_focus[focus_idx] == cle
        val = champs[cle]
        contenu = f"{val:<{largeur}}"[:largeur]
        attr = (
            curses.color_pair(2) | curses.A_BOLD
            if est_actif
            else curses.color_pair(1)
        )
        safe_addstr(win, y, x, "[", curses.A_DIM if not est_actif else attr)
        safe_addstr(win, y, x + 1, contenu, attr)
        safe_addstr(
            win, y, x + 1 + largeur, "]", curses.A_DIM if not est_actif else attr
        )
        return (y, x + 1 + min(len(val), largeur))

    while True:
        win.clear()
        win.box()
        titre = " FILTRES AVANCÉS DU JOURNAL "
        safe_addstr(
            win,
            0,
            max(2, (w_pop - len(titre)) // 2),
            titre,
            curses.color_pair(4) | curses.A_BOLD,
        )

        pos_curseurs: dict[str, tuple[int, int]] = {}
        x_val1 = 24
        x_lbl2 = 43
        x_val2 = 52

        # 1. N° de pièce
        safe_addstr(win, 2, 3, "1. N° de pièce", curses.color_pair(3) | curses.A_BOLD)
        pos_curseurs["id_op"] = _dessiner_champ(2, x_val1, "id_op", 12)

        # 2. Plage de dates
        safe_addstr(
            win, 4, 3, "2. Dates (JJ/MM[/AA])", curses.color_pair(3) | curses.A_BOLD
        )
        safe_addstr(win, 5, 6, "Du", curses.color_pair(1))
        pos_curseurs["date_min"] = _dessiner_champ(5, x_val1, "date_min", 12)
        safe_addstr(win, 5, x_lbl2, "Au", curses.color_pair(1))
        pos_curseurs["date_max"] = _dessiner_champ(5, x_val2, "date_max", 12)

        # 3. Libellé (flou)
        safe_addstr(
            win, 7, 3, "3. Libellé (flou)", curses.color_pair(3) | curses.A_BOLD
        )
        largeur_lib = max(24, w_pop - x_val1 - 5)
        pos_curseurs["libelle"] = _dessiner_champ(7, x_val1, "libelle", largeur_lib)

        # 4. Plage du montant global (sans EUR)
        safe_addstr(
            win, 9, 3, "4. Montant global", curses.color_pair(3) | curses.A_BOLD
        )
        safe_addstr(win, 10, 6, "Min", curses.color_pair(1))
        pos_curseurs["m_global_min"] = _dessiner_champ(10, x_val1, "m_global_min", 12)
        safe_addstr(win, 10, x_lbl2, "Max", curses.color_pair(1))
        pos_curseurs["m_global_max"] = _dessiner_champ(10, x_val2, "m_global_max", 12)

        # 5. Ligne précise au Débit / Crédit (sans EUR)
        safe_addstr(
            win, 12, 3, "5. Ligne précise", curses.color_pair(3) | curses.A_BOLD
        )
        safe_addstr(win, 13, 6, "Débit", curses.color_pair(1))
        pos_curseurs["m_debit"] = _dessiner_champ(13, x_val1, "m_debit", 12)
        safe_addstr(win, 13, x_lbl2, "Crédit", curses.color_pair(1))
        pos_curseurs["m_credit"] = _dessiner_champ(13, x_val2, "m_credit", 12)

        # Rappel discret de la règle borne unique = valeur exacte
        safe_addstr(
            win,
            h_pop - 4,
            3,
            "Astuce : 1 seule borne renseignée (Du/Au ou Min/Max) = valeur exacte.",
            curses.A_DIM,
        )
        safe_addstr(
            win,
            h_pop - 2,
            2,
            " [TAB/↑/↓] Champ  [ENTRÉE] Appliquer  [CTRL+R] Vider  [ÉCHAP] Annuler "[: w_pop - 4],
            curses.A_REVERSE,
        )

        cle_active = ordre_focus[focus_idx]
        y_c, x_c = pos_curseurs[cle_active]
        try:
            win.move(y_c, min(x_c, w_pop - 3))
        except curses.error:
            pass

        stdscr.refresh()
        win.refresh()

        try:
            key = win.get_wch()
        except curses.error:
            continue

        if key in (27, "\x1b"):
            curses.curs_set(0)
            return None
        elif key in (10, 13, "\n", "\r", curses.KEY_ENTER):
            curses.curs_set(0)
            return champs
        elif key in (18, "\x12"):  # CTRL+R : réinitialiser tous les champs
            for k_c in ordre_focus:
                champs[k_c] = ""
        elif key in (9, "\t", curses.KEY_DOWN):
            focus_idx = (focus_idx + 1) % len(ordre_focus)
        elif key in (curses.KEY_UP, curses.KEY_BTAB):
            focus_idx = (focus_idx - 1) % len(ordre_focus)
        elif key in (curses.KEY_BACKSPACE, 127, 8, "\x7f", "\b"):
            champs[cle_active] = champs[cle_active][:-1]
        elif isinstance(key, str) and key.isprintable():
            if len(champs[cle_active]) < limites[cle_active]:
                champs[cle_active] += key
