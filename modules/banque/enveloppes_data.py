"""Logique métier des Enveloppes Livret & Rapatriements (Menu 1.1.3 — écran ENV)."""

import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal
from xml.sax.saxutils import quoteattr

import core.bdd as bdd
import core.session as session
from core.bdd import exercice_est_cloture, get_connection
from modules.comptabilite.journal_data import obtenir_prochain_num_piece
from modules.utilisateurs.utilisateurs_data import enregistrer_audit
from utils.montants import ZERO_DECIMAL, arrondir_decimal, vers_decimal

CONFIG_ENVELOPPES_PATH = os.path.join(bdd.CONFIG_DIR, "enveloppes_livret.xml")

PREFIXES_LIBELLE_REGUL = (
    "Rapatriement enveloppes",
    "Régularisation enveloppes",
)


def _chemin_xml_env(chemin_xml: str | None = None) -> str:
    return chemin_xml or CONFIG_ENVELOPPES_PATH


def charger_config_enveloppes_xml(chemin_xml: str | None = None) -> dict:
    """Charge et valide config/enveloppes_livret.xml."""
    chemin = _chemin_xml_env(chemin_xml)
    if not os.path.exists(chemin):
        raise FileNotFoundError(f"Fichier de configuration introuvable : {chemin}")

    tree = ET.parse(chemin)
    racine = tree.getroot()
    if racine.tag != "enveloppes_livret":
        raise ValueError("Balise racine <enveloppes_livret> attendue.")

    compte_courant = str(racine.attrib.get("compte_courant", "51210")).strip()
    if len(compte_courant) != 5 or not compte_courant.isdigit():
        raise ValueError(
            f"Attribut compte_courant invalide : '{compte_courant}' (5 chiffres attendus)."
        )

    raw_seuil = str(racine.attrib.get("seuil_alerte", "100")).strip()
    seuil_alerte = arrondir_decimal(vers_decimal(raw_seuil or "100"))
    if seuil_alerte < ZERO_DECIMAL:
        raise ValueError("Le seuil d'alerte ne peut pas être négatif.")

    enveloppes: list[dict] = []
    for el in racine.findall("enveloppe"):
        cpt_env = str(el.attrib.get("compte", "")).strip()
        if len(cpt_env) != 5 or not cpt_env.isdigit():
            raise ValueError(
                f"Attribut compte invalide dans <enveloppe> : '{cpt_env}' (5 chiffres attendus)."
            )
        charges_brut = str(el.attrib.get("charges", "")).strip()
        charges = [c.strip() for c in charges_brut.split(",") if c.strip()]
        if not charges or any(not c.isdigit() or len(c) > 5 for c in charges):
            raise ValueError(
                f"Attribut charges invalide pour '{cpt_env}' : '{charges_brut}'."
            )
        exclure_brut = str(el.attrib.get("exclure", "")).strip()
        exclus = [c.strip() for c in exclure_brut.split(",") if c.strip()]
        if any(not c.isdigit() or len(c) > 5 for c in exclus):
            raise ValueError(
                f"Attribut exclure invalide pour '{cpt_env}' : '{exclure_brut}'."
            )
        libelle = str(el.attrib.get("libelle", "")).strip()
        actif = str(el.attrib.get("actif", "1")).strip() not in ("0", "false", "False")
        enveloppes.append(
            {
                "compte": cpt_env,
                "charges": charges,
                "charges_expr": ",".join(charges),
                "exclure": exclus,
                "libelle": libelle,
                "actif": actif,
            }
        )

    return {
        "compte_courant": compte_courant,
        "seuil_alerte": seuil_alerte,
        "enveloppes": enveloppes,
    }


def sauvegarder_config_enveloppes_xml(
    compte_courant: str,
    seuil_alerte: Decimal | float | str,
    enveloppes: list[dict],
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Met à jour config/enveloppes_livret.xml en préservant l'en-tête documentaire commenté."""
    chemin = _chemin_xml_env(chemin_xml)
    if not os.path.exists(chemin):
        return False, f"Fichier XML introuvable : {chemin}"

    cpt_cc = str(compte_courant or "").strip()
    if len(cpt_cc) != 5 or not cpt_cc.isdigit():
        return False, f"Compte courant invalide : '{cpt_cc}' (5 chiffres requis)."

    try:
        seuil_dec = arrondir_decimal(vers_decimal(str(seuil_alerte).replace(",", ".")))
        if seuil_dec < ZERO_DECIMAL:
            return False, "Le seuil d'alerte doit être positif ou nul."
    except Exception:
        return False, "Seuil d'alerte invalide."

    seuil_str = str(int(seuil_dec)) if seuil_dec == int(seuil_dec) else f"{seuil_dec:.2f}"

    lignes: list[str] = []
    for env in enveloppes:
        cpt = str(env.get("compte", "")).strip()
        if len(cpt) != 5 or not cpt.isdigit():
            return False, f"Compte enveloppe invalide : '{cpt}'."
        ch_raw = env.get("charges") or []
        if isinstance(ch_raw, str):
            ch_list = sorted({c.strip() for c in ch_raw.split(",") if c.strip()})
        else:
            ch_list = sorted({str(c).strip() for c in ch_raw if str(c).strip()})
        if not ch_list or any(not c.isdigit() or len(c) > 5 for c in ch_list):
            return False, f"Charges invalides pour '{cpt}'."

        ex_raw = env.get("exclure") or []
        if isinstance(ex_raw, str):
            ex_list = sorted({c.strip() for c in ex_raw.split(",") if c.strip()})
        else:
            ex_list = sorted({str(c).strip() for c in ex_raw if str(c).strip()})
        if any(not c.isdigit() or len(c) > 5 for c in ex_list):
            return False, f"Exclusions invalides pour '{cpt}'."

        attrs = [
            f"compte={quoteattr(cpt)}",
            f"charges={quoteattr(','.join(ch_list))}",
        ]
        if ex_list:
            attrs.append(f"exclure={quoteattr(','.join(ex_list))}")
        lib = str(env.get("libelle") or "").replace("\n", " ").replace("\r", "").strip()
        if lib:
            attrs.append(f"libelle={quoteattr(lib)}")
        attrs.append(f'actif="{"1" if env.get("actif", True) else "0"}"')
        lignes.append(f"    <enveloppe {' '.join(attrs)} />")

    if lignes:
        bloc = (
            f'<enveloppes_livret compte_courant={quoteattr(cpt_cc)} seuil_alerte={quoteattr(seuil_str)}>\n'
            + "\n".join(lignes)
            + "\n</enveloppes_livret>\n"
        )
    else:
        bloc = (
            f'<enveloppes_livret compte_courant={quoteattr(cpt_cc)} seuil_alerte={quoteattr(seuil_str)} />\n'
        )

    with open(chemin, "r", encoding="utf-8") as f:
        contenu = f.read()

    idx_fin_comm = contenu.find("-->")
    pos_recherche = idx_fin_comm + 3 if idx_fin_comm != -1 else 0
    idx_racine = contenu.find("<enveloppes_livret", pos_recherche)
    if idx_racine == -1:
        return False, "Balise <enveloppes_livret> introuvable."
    nouveau_contenu = contenu[:idx_racine] + bloc

    try:
        ET.fromstring(nouveau_contenu)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(nouveau_contenu)
        charger_config_enveloppes_xml(chemin)
        return True, "Configuration des enveloppes enregistrée."
    except Exception as exc:
        return False, f"Erreur lors de l'écriture XML : {exc}"


def ajouter_ou_maj_enveloppe_xml(
    compte_enveloppe: str,
    libelle: str,
    charges_inclus: list[str],
    charges_exclus: list[str] | None = None,
    index_existant: int | None = None,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Ajoute ou modifie une liaison enveloppe <-> charges dans config/enveloppes_livret.xml."""
    cpt = str(compte_enveloppe or "").strip()
    if len(cpt) != 5 or not cpt.isdigit():
        return False, "Choisissez un compte enveloppe imputable (5 chiffres)."
    inclus = sorted({str(c).strip() for c in (charges_inclus or []) if str(c).strip()})
    exclus = sorted({str(c).strip() for c in (charges_exclus or []) if str(c).strip()})
    if not inclus:
        return False, "Sélectionnez au moins un compte ou une racine de charge (+)."

    try:
        cfg = charger_config_enveloppes_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    envs = list(cfg["enveloppes"])
    for idx, e in enumerate(envs):
        if e["compte"] == cpt and idx != index_existant:
            return False, f"Le compte enveloppe '{cpt}' est déjà configuré."

    lib_clean = str(libelle or "").replace("\n", " ").replace("\r", "").strip()
    nouvelle = {
        "compte": cpt,
        "charges": inclus,
        "exclure": exclus,
        "libelle": lib_clean,
        "actif": True,
    }
    if index_existant is not None and 0 <= index_existant < len(envs):
        envs[index_existant] = nouvelle
        msg_ok = f"Enveloppe '{cpt}' mise à jour."
    else:
        envs.append(nouvelle)
        msg_ok = f"Enveloppe '{cpt}' ajoutée."

    ok, msg = sauvegarder_config_enveloppes_xml(
        cfg["compte_courant"], cfg["seuil_alerte"], envs, chemin_xml=chemin_xml
    )
    return (True, msg_ok) if ok else (False, msg)


def supprimer_enveloppe_xml(
    index_env: int, chemin_xml: str | None = None
) -> tuple[bool, str]:
    """Supprime une liaison enveloppe de config/enveloppes_livret.xml."""
    try:
        cfg = charger_config_enveloppes_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"

    envs = list(cfg["enveloppes"])
    if index_env < 0 or index_env >= len(envs):
        return False, "Enveloppe introuvable."
    sup = envs.pop(index_env)
    ok, msg = sauvegarder_config_enveloppes_xml(
        cfg["compte_courant"], cfg["seuil_alerte"], envs, chemin_xml=chemin_xml
    )
    return (True, f"Enveloppe '{sup['compte']}' supprimée.") if ok else (False, msg)


def maj_parametres_enveloppes_xml(
    compte_courant: str,
    seuil_alerte: Decimal | float | str,
    chemin_xml: str | None = None,
) -> tuple[bool, str]:
    """Met à jour le compte courant cible et le seuil d'alerte dans config/enveloppes_livret.xml."""
    try:
        cfg = charger_config_enveloppes_xml(chemin_xml)
    except Exception as exc:
        return False, f"Erreur lecture XML : {exc}"
    return sauvegarder_config_enveloppes_xml(
        compte_courant, seuil_alerte, cfg["enveloppes"], chemin_xml=chemin_xml
    )


def calculer_etat_enveloppes(
    annee: int | None = None, chemin_xml: str | None = None
) -> dict:
    """Calcule pour chaque enveloppe : Solde enveloppe, Charges payées, Déjà rapatrié et Écart à transférer."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    cfg = charger_config_enveloppes_xml(chemin_xml)
    compte_courant = cfg["compte_courant"]
    seuil_alerte = cfg["seuil_alerte"]

    conn = get_connection()
    try:
        rows_plan = conn.execute(
            "SELECT id_compte, libelle, est_racine FROM plan_de_comptes WHERE annee = ?;",
            (ex_cible,),
        ).fetchall()
        rows_mvt = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(o.type_op, 'COURANTE') AS type_op,
                   o.libelle AS libelle_op,
                   m.debit,
                   m.credit
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ? AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE';
            """,
            (ex_cible,),
        ).fetchall()
    finally:
        conn.close()

    libelles: dict[str, str] = {}
    tous_cpts: set[str] = set()
    for r in rows_plan:
        cid = str(r["id_compte"]).strip()
        libelles[cid] = str(r["libelle"] or "").replace("\n", " ").strip()
        if int(r["est_racine"] or 0) == 0:
            tous_cpts.add(cid)

    # Agrégats par compte sur l'exercice (hors CLOTURE)
    solde_par_cpt: dict[str, Decimal] = {}
    charges_courantes_par_cpt: dict[str, Decimal] = {}
    rapatrie_par_cpt: dict[str, Decimal] = {}

    for r in rows_mvt:
        cid = str(r["id_compte"]).strip()
        tous_cpts.add(cid)
        deb = arrondir_decimal(vers_decimal(r["debit"]))
        cred = arrondir_decimal(vers_decimal(r["credit"]))
        solde_par_cpt[cid] = arrondir_decimal(
            solde_par_cpt.get(cid, ZERO_DECIMAL) + deb - cred
        )
        if r["type_op"] == "COURANTE":
            charges_courantes_par_cpt[cid] = arrondir_decimal(
                charges_courantes_par_cpt.get(cid, ZERO_DECIMAL) + deb - cred
            )
            # Crédits sur enveloppe = rapatriements vers le CC ; Débits d'une écriture
            # de régularisation/retour viennent en déduction du déjà rapatrié.
            if cred > ZERO_DECIMAL:
                rapatrie_par_cpt[cid] = arrondir_decimal(
                    rapatrie_par_cpt.get(cid, ZERO_DECIMAL) + cred
                )
            lib_op = str(r["libelle_op"] or "").strip()
            if deb > ZERO_DECIMAL and lib_op.startswith(PREFIXES_LIBELLE_REGUL):
                rapatrie_par_cpt[cid] = arrondir_decimal(
                    rapatrie_par_cpt.get(cid, ZERO_DECIMAL) - deb
                )

    tous_cpts_tries = sorted(tous_cpts)
    lignes: list[dict] = []
    total_net = ZERO_DECIMAL
    nb_a_transferer = 0

    for idx_xml, env in enumerate(cfg["enveloppes"]):
        if not env.get("actif", True):
            continue
        cpt_env = env["compte"]
        charges_codes = env["charges"]
        exclus = env["exclure"]

        cpts_match: set[str] = set()
        for code in charges_codes:
            if len(code) == 5:
                cpts_match.add(code)
            else:
                for c in tous_cpts_tries:
                    if c.startswith(code):
                        cpts_match.add(c)
        if exclus:
            cpts_match = {
                c
                for c in cpts_match
                if not any(
                    (c == ex if len(ex) == 5 else c.startswith(ex)) for ex in exclus
                )
            }

        charges_payees = ZERO_DECIMAL
        for c in sorted(cpts_match):
            charges_payees = arrondir_decimal(
                charges_payees + charges_courantes_par_cpt.get(c, ZERO_DECIMAL)
            )

        solde_env = solde_par_cpt.get(cpt_env, ZERO_DECIMAL)
        deja_rapatrie = rapatrie_par_cpt.get(cpt_env, ZERO_DECIMAL)
        a_transferer = arrondir_decimal(charges_payees - deja_rapatrie)
        solde_apres = arrondir_decimal(solde_env - a_transferer)

        if a_transferer != ZERO_DECIMAL:
            total_net = arrondir_decimal(total_net + a_transferer)
            nb_a_transferer += 1

        if a_transferer == ZERO_DECIMAL:
            statut = "A_JOUR"
        elif a_transferer > ZERO_DECIMAL and solde_apres < ZERO_DECIMAL:
            statut = "DEPASSEMENT"  # Enveloppe passe en négatif après rapatriement (Option 2)
        elif a_transferer > ZERO_DECIMAL:
            statut = "A_RAPATRIER"
        else:
            statut = "A_REVERSER"  # Retour CC -> Livret (remboursement/avoir)

        lib_aff = env["libelle"] or libelles.get(cpt_env, f"Compte {cpt_env}")
        lignes.append(
            {
                "index_xml": idx_xml,
                "compte": cpt_env,
                "libelle": lib_aff,
                "charges": list(charges_codes),
                "exclure": list(exclus),
                "solde_enveloppe": solde_env,
                "charges_payees": charges_payees,
                "deja_rapatrie": deja_rapatrie,
                "a_transferer": a_transferer,
                "solde_apres": solde_apres,
                "statut": statut,
            }
        )

    return {
        "annee": ex_cible,
        "compte_courant": compte_courant,
        "libelle_compte_courant": libelles.get(compte_courant, compte_courant),
        "seuil_alerte": seuil_alerte,
        "lignes": lignes,
        "total_net": total_net,
        "nb_a_transferer": nb_a_transferer,
        "seuil_depasse": abs(total_net) >= seuil_alerte and total_net != ZERO_DECIMAL,
    }


def generer_ecriture_rapatriement_enveloppes(
    lignes_selectionnees: list[dict],
    date_op: str | None = None,
    annee: int | None = None,
    chemin_xml: str | None = None,
) -> tuple[bool, str, dict | None]:
    """Passe en comptabilité une écriture multi-lignes équilibrée entre le compte courant et les enveloppes."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    if exercice_est_cloture(ex_cible):
        return (
            False,
            f"REFUS : L'exercice {ex_cible} est clôturé. Génération d'écriture interdite.",
            None,
        )

    cfg = charger_config_enveloppes_xml(chemin_xml)
    compte_courant = cfg["compte_courant"]

    date_str = (date_op or "").strip() or session.obtenir_date_du_jour().strftime("%d/%m/%Y")
    try:
        dt_op = datetime.strptime(date_str, "%d/%m/%Y")
    except ValueError:
        return False, "Date invalide (format JJ/MM/AAAA requis).", None
    if dt_op.year != ex_cible:
        return (
            False,
            f"La date ({date_str}) doit appartenir à l'exercice actif ({ex_cible}).",
            None,
        )

    lignes_propres: list[tuple[str, Decimal]] = []
    total_net = ZERO_DECIMAL
    for item in lignes_selectionnees or []:
        cpt = str(item.get("compte", "")).strip()
        mnt = arrondir_decimal(vers_decimal(item.get("montant", item.get("a_transferer", 0))))
        if not cpt or mnt == ZERO_DECIMAL:
            continue
        lignes_propres.append((cpt, mnt))
        total_net = arrondir_decimal(total_net + mnt)

    if not lignes_propres:
        return False, "Aucune enveloppe avec montant non nul n'est sélectionnée.", None

    comptes_a_verifier = {cpt for cpt, _ in lignes_propres}
    if total_net != ZERO_DECIMAL:
        comptes_a_verifier.add(compte_courant)

    user_actif = session.obtenir_utilisateur_actif()
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE;")
        for cpt in sorted(comptes_a_verifier):
            existe = cur.execute(
                "SELECT 1 FROM plan_de_comptes WHERE annee = ? AND id_compte = ? AND est_racine = 0 LIMIT 1;",
                (ex_cible, cpt),
            ).fetchone()
            if not existe:
                conn.rollback()
                return (
                    False,
                    f"Le compte '{cpt}' est absent du plan de comptes {ex_cible}.",
                    None,
                )

        num_piece = obtenir_prochain_num_piece(cur, ex_cible)
        if total_net > ZERO_DECIMAL:
            libelle_op = (
                f"Rapatriement enveloppes livret -> {compte_courant} ({len(lignes_propres)} env.)"
            )
        else:
            libelle_op = (
                f"Régularisation enveloppes livret ({len(lignes_propres)} env.)"
            )

        cur.execute(
            """
            INSERT INTO operations (
                annee, num_piece, date_op, libelle, type_op, cree_par, modifie_par
            )
            VALUES (?, ?, ?, ?, 'COURANTE', ?, ?);
            """,
            (ex_cible, num_piece, date_str, libelle_op, user_actif, user_actif),
        )
        id_op = cur.lastrowid

        # Ligne compte courant (solde net)
        if total_net > ZERO_DECIMAL:
            cur.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, 0.0, 0);",
                (id_op, compte_courant, float(total_net)),
            )
        elif total_net < ZERO_DECIMAL:
            cur.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, 0.0, ?, 0);",
                (id_op, compte_courant, float(abs(total_net))),
            )

        # Lignes enveloppes (Crédit si rapatriement > 0, Débit si retour < 0)
        for cpt, mnt in lignes_propres:
            if mnt > ZERO_DECIMAL:
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, 0.0, ?, 0);",
                    (id_op, cpt, float(mnt)),
                )
            else:
                cur.execute(
                    "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, 0.0, 0);",
                    (id_op, cpt, float(abs(mnt))),
                )

        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la génération de l'écriture : {exc}", None
    finally:
        conn.close()

    enregistrer_audit(
        "BANQUE",
        "RAPATRIEMENT_ENV",
        f"Pièce #{num_piece} ({date_str}) : net {total_net:+.2f} € sur {len(lignes_propres)} enveloppe(s)",
        id_op=id_op,
        annee=ex_cible,
    )
    return (
        True,
        f"Écriture multi-lignes #{num_piece} générée ({len(lignes_propres)} enveloppe(s), net {total_net:+.2f} €).",
        {
            "id_op": id_op,
            "num_piece": num_piece,
            "total_net": total_net,
            "nb_enveloppes": len(lignes_propres),
        },
    )
