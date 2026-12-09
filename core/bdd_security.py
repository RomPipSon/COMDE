# bdd_security.py
import curses
import hashlib
import os
import sqlite3
from datetime import datetime, timedelta

# Configuration des chemins absolus basés sur la racine du projet
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_NAME = os.path.join(BASE_DIR, "data", "compta_perso.db")
DIR_SAV = os.path.join(BASE_DIR, "data", "SAVBDD")
HASH_FILE = os.path.join(BASE_DIR, "core", ".bdd_hash")


def verifier_sante_sqlite(chemin_db: str | None = None) -> tuple[bool, str]:
    """Vérifie l'intégrité structurelle d'une base SQLite via PRAGMA integrity_check."""
    cible = chemin_db if chemin_db is not None else DB_NAME
    if not os.path.exists(cible):
        return False, f"Fichier SQLite introuvable : {cible}"

    conn = None
    try:
        conn = sqlite3.connect(cible, timeout=10.0)
        rows = conn.execute("PRAGMA integrity_check;").fetchall()
        resultats = [str(r[0]).strip() for r in rows if r and r[0] is not None]
        if len(resultats) == 1 and resultats[0].lower() == "ok":
            return True, "Intégrité SQLite vérifiée (PRAGMA integrity_check = ok)."
        extrait = "; ".join(resultats[:3]) if resultats else "réponse vide"
        return (
            False,
            f"Base SQLite corrompue (PRAGMA integrity_check) : {extrait}",
        )
    except sqlite3.Error as exc:
        return (
            False,
            f"Base SQLite illisible ou corrompue (PRAGMA integrity_check) : {exc}",
        )
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def _copier_bdd_coherente(chemin_source: str, chemin_dest: str) -> None:
    """Copie cohérente d'une base SQLite via l'API officielle Connection.backup()."""
    conn_src = sqlite3.connect(chemin_source, timeout=10.0)
    try:
        conn_dst = sqlite3.connect(chemin_dest, timeout=10.0)
        try:
            conn_src.backup(conn_dst)
        finally:
            conn_dst.close()
    finally:
        conn_src.close()


def calculer_hash_bdd(chemin_db=None) -> str:
    """Calcule l'empreinte SHA-256 de la base de données par blocs."""
    cible = chemin_db if chemin_db is not None else DB_NAME
    if not os.path.exists(cible):
        return ""

    sha256 = hashlib.sha256()
    with open(cible, "rb") as f:
        while chunk := f.read(8192):
            sha256.update(chunk)

    return sha256.hexdigest()


def verifier_integrite_bdd(stdscr) -> bool:
    """Vérifie la base de données au démarrage grâce au hash figé."""
    if not os.path.exists(DB_NAME) or not os.path.exists(HASH_FILE):
        return True

    with open(HASH_FILE, "r", encoding="utf-8") as f:
        hash_attendu = f.read().strip()

    hash_actuel = calculer_hash_bdd()

    if hash_actuel == hash_attendu:
        return True

    return _afficher_popup_alerte_hash(stdscr)


def _parametres_sauvegarde_locale() -> tuple[str, int, int]:
    """Retourne (dossier_sav, nb_fichiers_proteges, nb_jours_retention) depuis la config locale."""
    try:
        import core.parametres as parametres

        cfg = parametres.charger_parametres_locaux()
        dossier = parametres.obtenir_dossier_savbdd(cfg, chemin_defaut_module=DIR_SAV)
        nb_fic = int(cfg.get("retention_nb_fichiers", 10))
        nb_jours = int(cfg.get("retention_jours", 15))
        return dossier, max(1, nb_fic), max(1, nb_jours)
    except Exception:
        return DIR_SAV, 10, 15


def nettoyer_anciennes_sauvegardes(
    dossier_sav: str | None = None,
    nb_fichiers: int | None = None,
    nb_jours: int | None = None,
):
    """Purge l'historique > nb_jours tout en protégeant les nb_fichiers fichiers les plus récents."""
    dir_cible, def_nb, def_jours = _parametres_sauvegarde_locale()
    dir_sav = dossier_sav if dossier_sav is not None else dir_cible
    garde_fou = max(1, int(nb_fichiers if nb_fichiers is not None else def_nb))
    jours = max(1, int(nb_jours if nb_jours is not None else def_jours))

    if not os.path.exists(dir_sav):
        return

    fichiers_sauvegarde = []

    # 1. Collecte et analyse des fichiers de sauvegarde valides
    for nom_fichier in os.listdir(dir_sav):
        if nom_fichier.startswith("secours_compta_") and nom_fichier.endswith(".db"):
            partie_nom = nom_fichier[:-3]  # Enlève le ".db"
            segments = partie_nom.split("_")

            if len(segments) == 5:
                str_date = segments[3]  # AAAAMMJJ
                str_heure = segments[4]  # HHMMSS
                try:
                    # Extraction combinée pour un tri chronologique parfait
                    date_heure_obj = datetime.strptime(
                        f"{str_date}_{str_heure}", "%Y%m%d_%H%M%S"
                    )
                    fichiers_sauvegarde.append((date_heure_obj, nom_fichier))
                except ValueError:
                    continue

    # 2. Tri chronologique décroissant (du plus récent au plus ancien)
    fichiers_sauvegarde.sort(key=lambda x: x[0], reverse=True)

    # 3. Application du garde-fou (les `garde_fou` fichiers les plus récents sont immunisés)
    date_limite = datetime.now() - timedelta(days=jours)

    for idx, (date_fichier, nom_fichier) in enumerate(fichiers_sauvegarde):
        if idx < garde_fou:
            # 🛡️ Garde-fou actif : les fichiers les plus récents sont immunisés, peu importe leur âge
            continue

        # Au-delà du garde-fou, on applique la limite de temps configurée
        if date_fichier < date_limite:
            chemin_complet = os.path.join(dir_sav, nom_fichier)
            try:
                os.remove(chemin_complet)
            except OSError:
                continue


def figer_hash_bdd() -> str:
    """Fusionne le journal WAL et gèle l'empreinte SHA-256 courante dans HASH_FILE.

    Utile après toute écriture finale en base (ex. journal d'audit des sauvegardes
    USB / Cloud à la fermeture, ou sortie sans sauvegarde locale) afin d'éviter une
    fausse alerte de rupture d'intégrité au démarrage suivant.
    """
    if not os.path.exists(DB_NAME):
        return ""

    try:
        conn_wal = sqlite3.connect(DB_NAME, timeout=10.0)
        conn_wal.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn_wal.close()
    except sqlite3.Error:
        pass

    nouveau_hash = calculer_hash_bdd()
    dossier_hash = os.path.dirname(HASH_FILE)
    if dossier_hash:
        os.makedirs(dossier_hash, exist_ok=True)
    with open(HASH_FILE, "w", encoding="utf-8") as f:
        f.write(nouveau_hash)
    return nouveau_hash


def sauvegarder_et_figer_hash() -> tuple[bool, str]:
    """Exécute la copie de secours, gèle l'empreinte et applique le nettoyage avec garde-fou."""
    try:
        if not os.path.exists(DB_NAME):
            return False, "Base de données inexistante, sauvegarde avortée."

        dir_sav, nb_fichiers, nb_jours = _parametres_sauvegarde_locale()

        # 0. Fusion du journal WAL dans le fichier .db avant empreinte et copie
        try:
            conn_wal = sqlite3.connect(DB_NAME, timeout=10.0)
            conn_wal.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            conn_wal.close()
        except sqlite3.Error:
            pass

        # 0 bis. Contrôle PRAGMA integrity_check avant toute copie de sauvegarde
        ok_sante, msg_sante = verifier_sante_sqlite(DB_NAME)
        if not ok_sante:
            return False, f"SAUVEGARDE AVORTÉE — {msg_sante}"

        # 1. Calcul et extraction du mini-hash
        nouveau_hash = calculer_hash_bdd()
        prefixe_hash = nouveau_hash[:8]

        # 2. Création du répertoire de secours
        os.makedirs(dir_sav, exist_ok=True)

        # 3. Génération du nom de fichier daté
        horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
        nom_secours = f"secours_compta_{prefixe_hash}_{horodatage}.db"
        chemin_secours = os.path.join(dir_sav, nom_secours)

        # 4. Copie cohérente de la base SQLite via l'API officielle backup()
        _copier_bdd_coherente(DB_NAME, chemin_secours)

        # 4 bis. Vérification de la copie produite avant de figer le hash et purger l'historique
        ok_copie, msg_copie = verifier_sante_sqlite(chemin_secours)
        if not ok_copie:
            try:
                os.remove(chemin_secours)
            except OSError:
                pass
            return False, f"SAUVEGARDE AVORTÉE (copie invalide) — {msg_copie}"

        # 5. Gel du hash de confiance
        dossier_hash = os.path.dirname(HASH_FILE)
        if dossier_hash:
            os.makedirs(dossier_hash, exist_ok=True)
        with open(HASH_FILE, "w", encoding="utf-8") as f:
            f.write(nouveau_hash)

        # 6. Lancement du nettoyage intelligent (Garde-fou + Purge configurés)
        nettoyer_anciennes_sauvegardes(dir_sav, nb_fichiers, nb_jours)

        return True, f"Sauvegarde : {nom_secours} (Sécurité {nb_fichiers} fichiers / {nb_jours}j OK)."
    except Exception as e:
        return False, f"Erreur lors de la sécurisation : {str(e)}"


def _afficher_popup_alerte_hash(stdscr) -> bool:
    """Fenêtre graphique d'alerte Curses en cas de rupture d'intégrité de la BDD."""
    curses.curs_set(0)
    h_s, w_s = stdscr.getmaxyx()
    h_pop, w_pop = 12, 68
    y_pop, x_pop = (h_s - h_pop) // 2, (w_s - w_pop) // 2

    win = curses.newwin(h_pop, w_pop, y_pop, x_pop)

    while True:
        win.clear()
        win.box()
        win.addstr(
            0,
            2,
            " ⚠️ ATTENTION : RUPTURE D'INTÉGRITÉ DE LA BDD ⚠️ ",
            curses.color_pair(4) | curses.A_BOLD
            if curses.has_colors()
            else curses.A_REVERSE,
        )

        win.addstr(
            2,
            4,
            "La base de données actuelle ne correspond pas à la clé",
            curses.A_BOLD,
        )
        win.addstr(3, 4, "de hash enregistrée lors de votre dernière session.")
        win.addstr(
            5, 4, "Le fichier a pu être modifié, remplacé ou déplacé en externe."
        )

        win.addstr(
            7,
            4,
            "Voulez-vous travailler sur cette base de données quand même ?",
            curses.color_pair(3),
        )
        win.addstr(
            9,
            6,
            "[O] Oui (Accepter la BDD)      [N] Non (Quitter le logiciel)",
            curses.A_BOLD,
        )

        stdscr.refresh()
        win.refresh()

        key = stdscr.getch()
        if key in (ord("o"), ord("O")):
            return True
        elif key in (ord("n"), ord("N"), 27):
            return False
