"""Moteur extensible de contrôles et de détection d'anomalies comptables.

Chaque contrôle est une fonction autonome enregistrée via le décorateur
`@enregistrer_controle(identifiant, description)`.
Pour ajouter un nouveau contrôle :
  1. Écrire une fonction `(annee: int, date_ref: date, params: dict) -> list[dict]`
     décorée par `@enregistrer_controle("mon_controle", "Description")`.
  2. (Optionnel) Déclarer `<controle id="mon_controle" actif="1" />` dans
     `config/tableau_bord.xml` pour pouvoir l'activer/désactiver ou le paramétrer.
"""

from datetime import date, datetime
from decimal import Decimal
import hashlib
from typing import Callable

import core.bdd_bank as bdd_bank
import core.session as session
from core.bdd import get_connection
from modules.tiers.tiers_data import lister_echeancier_global
from utils.montants import ZERO_DECIMAL, arrondir_decimal, vers_decimal

# Registre global des fonctions de contrôle : id -> {"id", "description", "fonction"}
REGISTRE_CONTROLES: dict[str, dict] = {}

ORDRE_SEVERITE: dict[str, int] = {
    "ERREUR": 0,
    "ALERTE": 1,
    "INFO": 2,
}

# Erreurs structurelles critiques qui ne doivent jamais être masquées par acquittement
CONTROLES_NON_ACQUITTABLES: frozenset[str] = frozenset(
    {
        "pieces_desequilibrees",
        "equilibre_bilan_global",
        "integrite_imputations",
    }
)


def enregistrer_controle(identifiant: str, description: str) -> Callable:
    """Décorateur enregistrant une fonction de contrôle dans REGISTRE_CONTROLES."""
    id_propre = str(identifiant or "").strip()
    if not id_propre:
        raise ValueError("L'identifiant d'un contrôle ne peut pas être vide.")

    def decorateur(fn: Callable) -> Callable:
        REGISTRE_CONTROLES[id_propre] = {
            "id": id_propre,
            "description": str(description or "").strip(),
            "fonction": fn,
        }
        return fn

    return decorateur


def calculer_empreinte_alerte(
    controle_id: str,
    titre: str = "",
    detail: str = "",
    compte: str = "",
    cle_empreinte: str = "",
) -> str:
    """Calcule une empreinte déterministe (SHA-256 tronqué) identifiant une alerte précise."""
    cid = str(controle_id or "").strip()
    if cle_empreinte:
        brut = f"{cid}|{str(cle_empreinte).strip()}"
    else:
        brut = f"{cid}|{str(compte or '').strip()}|{str(titre or '').strip()}|{str(detail or '').strip()}"
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()[:24]


def _creer_alerte(
    controle_id: str,
    severite: str,
    titre: str,
    detail: str,
    compte: str = "",
    cle_empreinte: str = "",
) -> dict:
    """Construit un dictionnaire d'alerte normalisé pour l'affichage UI."""
    sev = str(severite or "ALERTE").upper()
    if sev not in ORDRE_SEVERITE:
        sev = "ALERTE"
    empreinte = calculer_empreinte_alerte(
        controle_id=controle_id,
        titre=titre,
        detail=detail,
        compte=compte,
        cle_empreinte=cle_empreinte,
    )
    return {
        "controle_id": controle_id,
        "severite": sev,
        "titre": titre,
        "detail": detail,
        "compte": compte,
        "empreinte": empreinte,
        "acquittable": controle_id not in CONTROLES_NON_ACQUITTABLES,
        "est_acquittee": False,
        "id_acquittement": None,
        "motif_acquittement": "",
        "date_acquittement": "",
        "agent_acquittement": "",
    }


def _parser_date_fr(date_str: str) -> date | None:
    """Parse une date JJ/MM/AAAA (ou horodatage JJ/MM/AAAA HH:MM:SS) en date."""
    if not date_str:
        return None
    brut = str(date_str).strip()
    try:
        return datetime.strptime(brut[:10], "%d/%m/%Y").date()
    except ValueError:
        return None


def _param_int(params: dict, cle: str, defaut: int) -> int:
    """Lit un paramètre entier depuis params XML avec valeur par défaut sécurisée."""
    try:
        val = int(str(params.get(cle, defaut)).strip())
        return max(0, val)
    except Exception:
        return defaut


@enregistrer_controle(
    "comptes_a_lenvers",
    "Détecte les comptes imputables dont le solde contredit le sens naturel (D/C) du plan.",
)
def controle_comptes_a_lenvers(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale tout compte imputable au solde non nul contraire à son sens_naturel."""
    ignorer_brut = str(params.get("ignorer", "471,580") or "")
    prefixes_ignores = tuple(
        p.strip() for p in ignorer_brut.split(",") if p.strip()
    )

    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT p.id_compte, p.libelle, p.sens_naturel,
                   COALESCE(SUM(m.debit), 0.0) AS total_debit,
                   COALESCE(SUM(m.credit), 0.0) AS total_credit
            FROM plan_de_comptes p
            INNER JOIN mouvements m ON TRIM(m.id_compte) = p.id_compte
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE p.annee = ? AND o.annee = ? AND p.est_racine = 0
            GROUP BY p.id_compte, p.libelle, p.sens_naturel
            ORDER BY p.id_compte ASC;
            """,
            (annee, annee),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        id_cpt = str(r["id_compte"]).strip()
        if prefixes_ignores and id_cpt.startswith(prefixes_ignores):
            continue

        sens = str(r["sens_naturel"] or "").strip().upper()
        if sens not in ("D", "C"):
            continue

        debit = arrondir_decimal(vers_decimal(r["total_debit"]))
        credit = arrondir_decimal(vers_decimal(r["total_credit"]))
        solde_dc = arrondir_decimal(debit - credit)  # >0 = Débiteur, <0 = Créditeur
        if solde_dc == ZERO_DECIMAL:
            continue

        inverse = (sens == "D" and solde_dc < ZERO_DECIMAL) or (
            sens == "C" and solde_dc > ZERO_DECIMAL
        )
        if not inverse:
            continue

        sens_constate = "Créditeur" if solde_dc < ZERO_DECIMAL else "Débiteur"
        sens_attendu = "Débit" if sens == "D" else "Crédit"
        montant_abs = abs(solde_dc)
        lib = str(r["libelle"] or "").replace("\n", " ").strip()
        sev = "ERREUR" if id_cpt.startswith("512") else "ALERTE"
        alertes.append(
            _creer_alerte(
                "comptes_a_lenvers",
                sev,
                "Compte à l'envers",
                f"{id_cpt} ({lib}) : solde {sens_constate} {montant_abs:.2f} € (attendu : {sens_attendu})",
                compte=id_cpt,
            )
        )
    return alertes


@enregistrer_controle(
    "echeances_tiers_depassees",
    "Détecte les créances et dettes tiers non lettrées dont la date d'échéance est dépassée.",
)
def controle_echeances_tiers_depassees(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale chaque créance ou dette non soldée dont la date d'échéance est antérieure à date_ref."""
    echeances = lister_echeancier_global(annee=annee)
    alertes: list[dict] = []
    for ech in echeances:
        dt_ech = _parser_date_fr(ech.get("date_echeance") or "")
        if not dt_ech or dt_ech >= date_ref:
            continue

        jours = (date_ref - dt_ech).days
        credit = arrondir_decimal(vers_decimal(ech.get("credit", 0)))
        debit = arrondir_decimal(vers_decimal(ech.get("debit", 0)))
        id_tiers = str(ech.get("id_tiers", "")).strip()
        nom = str(ech.get("nom", "")).replace("\n", " ").strip()

        if credit > ZERO_DECIMAL:
            alertes.append(
                _creer_alerte(
                    "echeances_tiers_depassees",
                    "ERREUR",
                    "Dette échue",
                    f"{id_tiers} {nom} : {credit:.2f} € échue le {ech['date_echeance']} ({jours} j de retard)",
                    compte=id_tiers,
                )
            )
        elif debit > ZERO_DECIMAL:
            alertes.append(
                _creer_alerte(
                    "echeances_tiers_depassees",
                    "ALERTE",
                    "Créance échue",
                    f"{id_tiers} {nom} : {debit:.2f} € échue le {ech['date_echeance']} ({jours} j de retard)",
                    compte=id_tiers,
                )
            )
    return alertes


@enregistrer_controle(
    "comptes_attente_471",
    "Détecte les comptes d'attente (471xx) présentant un solde non nul sur l'exercice.",
)
def controle_comptes_attente_471(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale tout compte 471xx dont le solde sur l'exercice n'est pas soldé."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(p.libelle, 'Compte d''attente') AS libelle,
                   COALESCE(SUM(m.debit), 0.0) AS total_debit,
                   COALESCE(SUM(m.credit), 0.0) AS total_credit
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            LEFT JOIN plan_de_comptes p
                   ON p.id_compte = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ? AND TRIM(m.id_compte) LIKE '471%'
            GROUP BY TRIM(m.id_compte), p.libelle
            ORDER BY TRIM(m.id_compte) ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        solde = arrondir_decimal(
            vers_decimal(r["total_debit"]) - vers_decimal(r["total_credit"])
        )
        if solde == ZERO_DECIMAL:
            continue
        id_cpt = str(r["id_compte"]).strip()
        lib = str(r["libelle"] or "").replace("\n", " ").strip()
        alertes.append(
            _creer_alerte(
                "comptes_attente_471",
                "ALERTE",
                "Compte d'attente",
                f"{id_cpt} ({lib}) non soldé : {solde:+.2f} € à ventiler",
                compte=id_cpt,
            )
        )
    return alertes


@enregistrer_controle(
    "abonnements_en_retard",
    "Détecte les échéances d'abonnements au statut A_VENIR dont la date est dépassée.",
)
def controle_abonnements_en_retard(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les échéances d'abonnements A_VENIR échues avant date_ref."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT e.date_echeance, e.montant, e.libelle
            FROM abonnements_echeances e
            INNER JOIN abonnements a ON a.id_abonnement = e.id_abonnement
            WHERE e.annee = ? AND e.statut = 'A_VENIR' AND a.actif = 1
            ORDER BY e.mois ASC, e.id_echeance ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        mnt = arrondir_decimal(vers_decimal(r["montant"]))
        if mnt <= ZERO_DECIMAL:
            continue
        dt_prev = _parser_date_fr(r["date_echeance"] or "")
        if not dt_prev or dt_prev >= date_ref:
            continue
        jours = (date_ref - dt_prev).days
        nom = str(r["libelle"] or "").replace("\n", " ").strip()
        alertes.append(
            _creer_alerte(
                "abonnements_en_retard",
                "ALERTE",
                "Abonnement en retard",
                f"{nom} : {mnt:.2f} € prévu le {r['date_echeance']} ({jours} j de retard)",
            )
        )
    return alertes


@enregistrer_controle(
    "pieces_desequilibrees",
    "Vérifie l'équilibre Débit = Crédit de chaque pièce comptable de l'exercice.",
)
def controle_pieces_desequilibrees(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale toute pièce comptable dont la somme des débits diffère de la somme des crédits."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT o.id_op, o.num_piece, o.date_op, o.libelle,
                   m.debit, m.credit
            FROM operations o
            LEFT JOIN mouvements m ON m.id_op = o.id_op
            WHERE o.annee = ?
            ORDER BY o.num_piece ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    totaux_par_op: dict[int, dict] = {}
    for r in rows:
        id_op = int(r["id_op"])
        if id_op not in totaux_par_op:
            totaux_par_op[id_op] = {
                "num_piece": r["num_piece"],
                "date_op": r["date_op"],
                "libelle": r["libelle"],
                "debit": ZERO_DECIMAL,
                "credit": ZERO_DECIMAL,
            }
        if r["debit"] is not None:
            totaux_par_op[id_op]["debit"] = arrondir_decimal(
                totaux_par_op[id_op]["debit"] + vers_decimal(r["debit"])
            )
        if r["credit"] is not None:
            totaux_par_op[id_op]["credit"] = arrondir_decimal(
                totaux_par_op[id_op]["credit"] + vers_decimal(r["credit"])
            )

    alertes: list[dict] = []
    for info in totaux_par_op.values():
        ecart = arrondir_decimal(info["debit"] - info["credit"])
        if ecart != ZERO_DECIMAL:
            lib = str(info["libelle"] or "").replace("\n", " ").strip()
            alertes.append(
                _creer_alerte(
                    "pieces_desequilibrees",
                    "ERREUR",
                    "Pièce déséquilibrée",
                    f"Pièce #{info['num_piece']} ({info['date_op']} - {lib}) : écart de {ecart:+.2f} €",
                )
            )
    return alertes


@enregistrer_controle(
    "virements_internes_580",
    "Détecte les comptes de virements internes (580xx) non soldés à 0,00 €.",
)
def controle_virements_internes_580(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale tout compte 580xx non soldé (transfert interne saisi d'un seul côté)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(p.libelle, 'Virements internes') AS libelle,
                   COALESCE(SUM(m.debit), 0.0) AS total_debit,
                   COALESCE(SUM(m.credit), 0.0) AS total_credit
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            LEFT JOIN plan_de_comptes p
                   ON p.id_compte = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ? AND TRIM(m.id_compte) LIKE '580%'
            GROUP BY TRIM(m.id_compte), p.libelle
            ORDER BY TRIM(m.id_compte) ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        solde = arrondir_decimal(
            vers_decimal(r["total_debit"]) - vers_decimal(r["total_credit"])
        )
        if solde == ZERO_DECIMAL:
            continue
        id_cpt = str(r["id_compte"]).strip()
        lib = str(r["libelle"] or "").replace("\n", " ").strip()
        alertes.append(
            _creer_alerte(
                "virements_internes_580",
                "ALERTE",
                "Virement interne",
                f"{id_cpt} ({lib}) non soldé : {solde:+.2f} € (vérifier la contrepartie)",
                compte=id_cpt,
            )
        )
    return alertes


@enregistrer_controle(
    "suspens_bancaires_anciens",
    "Détecte les mouvements comptables sur comptes bancaires non rapprochés depuis plus de X jours.",
)
def controle_suspens_bancaires_anciens(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les écritures 512xx liées à une banque non rapprochées au-delà du seuil `jours` (défaut 45)."""
    bdd_bank.initialiser_tables_banque()
    seuil_jours = _param_int(params, "jours", 45)
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT o.num_piece, o.date_op, o.libelle, TRIM(m.id_compte) AS id_compte,
                   m.debit, m.credit, cb.libelle AS lib_banque
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            INNER JOIN comptes_bancaires_liaisons l ON l.id_compte = TRIM(m.id_compte)
            INNER JOIN comptes_bancaires cb ON cb.id_compte_banque = l.id_compte_banque
            WHERE o.annee = ?
              AND o.type_op = 'COURANTE'
              AND m.est_rapproche = 0
              AND cb.actif = 1
              AND COALESCE(cb.type_compte, 'BANQUE') = 'BANQUE'
            ORDER BY o.num_piece ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        dt_op = _parser_date_fr(r["date_op"] or "")
        if not dt_op:
            continue
        age = (date_ref - dt_op).days
        if age <= seuil_jours:
            continue
        mnt = arrondir_decimal(vers_decimal(r["debit"]) - vers_decimal(r["credit"]))
        lib = str(r["libelle"] or "").replace("\n", " ").strip()
        alertes.append(
            _creer_alerte(
                "suspens_bancaires_anciens",
                "ALERTE",
                "Suspens bancaire",
                f"Pièce #{r['num_piece']} ({r['date_op']}, {age} j) {r['lib_banque']} : {mnt:+.2f} € — {lib}",
                compte=str(r["id_compte"]).strip(),
            )
        )
    return alertes


@enregistrer_controle(
    "releves_ofx_en_attente",
    "Détecte les lignes de relevés OFX non rapprochées (et non écartées) depuis plus de X jours.",
)
def controle_releves_ofx_en_attente(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les opérations bancaires OFX en attente de comptabilisation au-delà de `jours` (défaut 30)."""
    bdd_bank.initialiser_tables_banque()
    seuil_jours = _param_int(params, "jours", 30)
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT rl.date_operation, rl.montant, rl.libelle, cb.libelle AS lib_banque
            FROM releves_lignes rl
            INNER JOIN comptes_bancaires cb ON cb.id_compte_banque = rl.id_compte_banque
            WHERE rl.annee <= ?
              AND rl.est_rapproche = 0
              AND COALESCE(rl.est_ecarte, 0) = 0
              AND cb.actif = 1
            ORDER BY rl.id_releve_ligne ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    par_banque: dict[str, dict] = {}
    for r in rows:
        dt_op = _parser_date_fr(r["date_operation"] or "")
        if not dt_op:
            continue
        age = (date_ref - dt_op).days
        if age <= seuil_jours:
            continue
        b_nom = str(r["lib_banque"] or "Banque").strip()
        if b_nom not in par_banque:
            par_banque[b_nom] = {"nb": 0, "total": ZERO_DECIMAL, "max_age": 0}
        par_banque[b_nom]["nb"] += 1
        par_banque[b_nom]["total"] = arrondir_decimal(
            par_banque[b_nom]["total"] + vers_decimal(r["montant"])
        )
        if age > par_banque[b_nom]["max_age"]:
            par_banque[b_nom]["max_age"] = age

    alertes: list[dict] = []
    for b_nom, info in sorted(par_banque.items()):
        alertes.append(
            _creer_alerte(
                "releves_ofx_en_attente",
                "ALERTE",
                "OFX non rapproché",
                f"{b_nom} : {info['nb']} ligne(s) > {seuil_jours} j (max {info['max_age']} j, net {info['total']:+.2f} €)",
            )
        )
    return alertes


@enregistrer_controle(
    "doublons_potentiels_journal",
    "Détecte les pièces courantes potentiellement saisies en double (même montant, même compte, date proche).",
)
def controle_doublons_potentiels_journal(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Repère les paires de pièces COURANTE ayant même signature comptable à ± `jours` (défaut 1)."""
    ecart_max_jours = _param_int(params, "jours", 1)
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT o.id_op, o.num_piece, o.date_op, o.libelle,
                   TRIM(m.id_compte) AS id_compte, m.debit, m.credit,
                   ae.id_abonnement
            FROM operations o
            INNER JOIN mouvements m ON m.id_op = o.id_op
            LEFT JOIN abonnements_echeances ae ON ae.id_op = o.id_op
            WHERE o.annee = ? AND COALESCE(o.type_op, 'COURANTE') = 'COURANTE'
            ORDER BY o.num_piece ASC, m.id_mouvement ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    pieces: dict[int, dict] = {}
    for r in rows:
        id_op = int(r["id_op"])
        if id_op not in pieces:
            pieces[id_op] = {
                "id_op": id_op,
                "num_piece": r["num_piece"],
                "date_op": r["date_op"],
                "dt": _parser_date_fr(r["date_op"] or ""),
                "libelle": str(r["libelle"] or "").replace("\n", " ").strip(),
                "id_abonnement": (
                    int(r["id_abonnement"]) if r["id_abonnement"] is not None else None
                ),
                "lignes": [],
                "total": ZERO_DECIMAL,
            }
        deb = arrondir_decimal(vers_decimal(r["debit"]))
        cred = arrondir_decimal(vers_decimal(r["credit"]))
        pieces[id_op]["lignes"].append((str(r["id_compte"]).strip(), deb, cred))
        pieces[id_op]["total"] = arrondir_decimal(pieces[id_op]["total"] + deb)

    groupes: dict[tuple, list[dict]] = {}
    for p in pieces.values():
        if p["total"] <= ZERO_DECIMAL or p["dt"] is None:
            continue
        sig = tuple(sorted(p["lignes"]))
        groupes.setdefault(sig, []).append(p)

    alertes: list[dict] = []
    for liste in groupes.values():
        if len(liste) < 2:
            continue
        liste.sort(key=lambda x: (x["dt"], x["num_piece"]))
        for i in range(len(liste) - 1):
            p1, p2 = liste[i], liste[i + 1]
            # Deux échéances issues de deux abonnements distincts (ex: ALPAF Romain vs Lili,
            # SNCF Romain vs Lili) sont légitimes et ne constituent pas un doublon.
            if (
                p1["id_abonnement"] is not None
                and p2["id_abonnement"] is not None
                and p1["id_abonnement"] != p2["id_abonnement"]
            ):
                continue
            diff_j = abs((p2["dt"] - p1["dt"]).days)
            if diff_j <= ecart_max_jours:
                id_a, id_b = sorted((p1["id_op"], p2["id_op"]))
                alertes.append(
                    _creer_alerte(
                        "doublons_potentiels_journal",
                        "ALERTE",
                        "Doublon potentiel",
                        f"Pièces #{p1['num_piece']} ({p1['date_op']}) & #{p2['num_piece']} ({p2['date_op']}) : "
                        f"même écriture de {p1['total']:.2f} € ({p1['libelle'][:35]})",
                        cle_empreinte=f"ops:{id_a}:{id_b}",
                    )
                )
    return alertes


@enregistrer_controle(
    "resultat_non_affecte",
    "Détecte un solde non nul sur 12000 (Bénéfice) ou 12900 (Perte) hors écriture de clôture.",
)
def controle_resultat_non_affecte(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale si le résultat de l'exercice précédent (12000/12900) n'a pas encore été affecté."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(SUM(m.debit), 0.0) AS deb,
                   COALESCE(SUM(m.credit), 0.0) AS cred
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') != 'CLOTURE'
              AND TRIM(m.id_compte) IN ('12000', '12900')
            GROUP BY TRIM(m.id_compte)
            ORDER BY TRIM(m.id_compte) ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for r in rows:
        solde = arrondir_decimal(vers_decimal(r["deb"]) - vers_decimal(r["cred"]))
        if solde == ZERO_DECIMAL:
            continue
        id_cpt = str(r["id_compte"]).strip()
        alertes.append(
            _creer_alerte(
                "resultat_non_affecte",
                "ALERTE",
                "Résultat non affecté",
                f"Compte {id_cpt} non soldé ({abs(solde):.2f} €) : affecter le résultat N-1 (106/110/119)",
                compte=id_cpt,
            )
        )
    return alertes


@enregistrer_controle(
    "integrite_imputations",
    "Vérifie l'absence de pièces hors exercice, vides, à montant nul ou imputées sur compte invalide/racine.",
)
def controle_integrite_imputations(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Contrôle d'intégrité structurelle du Journal (dates, comptes existants/imputables, pièces vides)."""
    conn = get_connection()
    try:
        ops = conn.execute(
            """
            SELECT o.id_op, o.num_piece, o.date_op, o.libelle,
                   COUNT(m.id_mouvement) AS nb_mvt
            FROM operations o
            LEFT JOIN mouvements m ON m.id_op = o.id_op
            WHERE o.annee = ?
            GROUP BY o.id_op, o.num_piece, o.date_op, o.libelle
            ORDER BY o.num_piece ASC;
            """,
            (annee,),
        ).fetchall()

        mvts_invalides = conn.execute(
            """
            SELECT o.num_piece, TRIM(m.id_compte) AS id_compte, m.debit, m.credit,
                   p.est_racine
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            LEFT JOIN plan_de_comptes p
                   ON p.id_compte = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ?
              AND (p.id_compte IS NULL OR p.est_racine != 0 OR (m.debit = 0 AND m.credit = 0))
            ORDER BY o.num_piece ASC;
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    alertes: list[dict] = []
    for o in ops:
        dt_op = _parser_date_fr(o["date_op"] or "")
        if dt_op is None or dt_op.year != annee:
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ERREUR",
                    "Date hors exercice",
                    f"Pièce #{o['num_piece']} datée du '{o['date_op']}' sur l'exercice {annee}",
                )
            )
        if int(o["nb_mvt"]) == 0:
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ALERTE",
                    "Pièce vide",
                    f"Pièce #{o['num_piece']} ({o['date_op']}) ne contient aucun mouvement comptable",
                )
            )
        if not str(o["libelle"] or "").strip():
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ALERTE",
                    "Libellé vide",
                    f"Pièce #{o['num_piece']} ({o['date_op']}) sans libellé",
                )
            )

    for m in mvts_invalides:
        id_cpt = str(m["id_compte"]).strip()
        if m["est_racine"] is None:
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ERREUR",
                    "Compte inconnu",
                    f"Pièce #{m['num_piece']} : compte '{id_cpt}' absent du plan {annee}",
                    compte=id_cpt,
                )
            )
        elif int(m["est_racine"]) != 0:
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ERREUR",
                    "Imputation racine",
                    f"Pièce #{m['num_piece']} : mouvement imputé sur compte racine '{id_cpt}'",
                    compte=id_cpt,
                )
            )
        else:
            alertes.append(
                _creer_alerte(
                    "integrite_imputations",
                    "ALERTE",
                    "Ligne à 0,00 €",
                    f"Pièce #{m['num_piece']} : ligne nulle (Débit=0, Crédit=0) sur '{id_cpt}'",
                    compte=id_cpt,
                )
            )
    return alertes


@enregistrer_controle(
    "tiers_a_lettrer",
    "Détecte les comptes tiers soldés à 0,00 € mais contenant encore des mouvements non lettrés.",
)
def controle_tiers_a_lettrer(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les tiers dont les écritures non lettrées s'annulent exactement (lettrage à effectuer)."""
    echeances = lister_echeancier_global(annee=annee)
    par_tiers: dict[str, dict] = {}
    for ech in echeances:
        tid = str(ech.get("id_tiers", "")).strip()
        if tid not in par_tiers:
            par_tiers[tid] = {
                "nom": str(ech.get("nom", "")).replace("\n", " ").strip(),
                "nb": 0,
                "solde": ZERO_DECIMAL,
            }
        deb = arrondir_decimal(vers_decimal(ech.get("debit", 0)))
        cred = arrondir_decimal(vers_decimal(ech.get("credit", 0)))
        par_tiers[tid]["nb"] += 1
        par_tiers[tid]["solde"] = arrondir_decimal(par_tiers[tid]["solde"] + deb - cred)

    alertes: list[dict] = []
    for tid, info in sorted(par_tiers.items()):
        if info["nb"] >= 2 and info["solde"] == ZERO_DECIMAL:
            alertes.append(
                _creer_alerte(
                    "tiers_a_lettrer",
                    "INFO",
                    "Tiers à lettrer",
                    f"{tid} ({info['nom']}) : solde 0,00 € avec {info['nb']} mouvement(s) non lettré(s)",
                    compte=tid,
                )
            )
    return alertes


@enregistrer_controle(
    "tiers_sans_echeance",
    "Détecte les créances et dettes tiers non lettrées sans date d'échéance renseignée.",
)
def controle_tiers_sans_echeance(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les mouvements tiers ouverts qui n'ont pas de date d'échéance."""
    echeances = lister_echeancier_global(annee=annee)
    sans_date = [e for e in echeances if not str(e.get("date_echeance") or "").strip()]
    if not sans_date:
        return []

    total = ZERO_DECIMAL
    for e in sans_date:
        total = arrondir_decimal(
            total + vers_decimal(e.get("debit", 0)) + vers_decimal(e.get("credit", 0))
        )
    return [
        _creer_alerte(
            "tiers_sans_echeance",
            "INFO",
            "Échéance manquante",
            f"{len(sans_date)} mouvement(s) tiers non lettré(s) sans date d'échéance ({total:.2f} €)",
        )
    ]


@enregistrer_controle(
    "concordance_banque_obsolete",
    "Signale un compte bancaire actif sans contrôle de concordance récent ou avec écart résiduel.",
)
def controle_concordance_banque_obsolete(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie qu'un contrôle de concordance conforme a été archivé dans les X derniers jours (défaut 60)."""
    bdd_bank.initialiser_tables_banque()
    seuil_jours = _param_int(params, "jours", 60)
    conn = get_connection()
    try:
        banques = conn.execute(
            """
            SELECT id_compte_banque, nom_banque, libelle
            FROM comptes_bancaires
            WHERE actif = 1 AND COALESCE(type_compte, 'BANQUE') = 'BANQUE'
            ORDER BY est_principal DESC, libelle ASC;
            """
        ).fetchall()

        from modules.banque.banques_data import calculer_etat_concordance_bancaire

        alertes: list[dict] = []
        for cb in banques:
            id_cb = int(cb["id_compte_banque"])
            nb_rel = int(
                conn.execute(
                    "SELECT COUNT(*) AS n FROM releves_lignes WHERE id_compte_banque = ? AND annee = ?;",
                    (id_cb, annee),
                ).fetchone()["n"]
                or 0
            )
            nb_mvt = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS n
                    FROM mouvements m
                    INNER JOIN operations o ON o.id_op = m.id_op
                    INNER JOIN comptes_bancaires_liaisons l ON l.id_compte = TRIM(m.id_compte)
                    WHERE l.id_compte_banque = ? AND o.annee = ?;
                    """,
                    (id_cb, annee),
                ).fetchone()["n"]
                or 0
            )
            # Ignorer les comptes vierges sans aucune activité comptable ni OFX sur l'exercice
            if nb_rel + nb_mvt == 0:
                continue

            # 1. Calcul en temps réel (en lecture seule, sans polluer l'historique)
            #    dès qu'au moins une ligne de relevé existe sur l'exercice.
            ecart_direct = None
            if nb_rel > 0:
                try:
                    etat_direct = calculer_etat_concordance_bancaire(id_cb, annee=annee)
                    ecart_direct = arrondir_decimal(vers_decimal(etat_direct["ecart"]))
                except Exception:
                    ecart_direct = None

            if ecart_direct is not None and ecart_direct != ZERO_DECIMAL:
                alertes.append(
                    _creer_alerte(
                        "concordance_banque_obsolete",
                        "ALERTE",
                        "Écart concordance",
                        f"{cb['libelle']} : écart de concordance en cours ({ecart_direct:+.2f} €) — Menu 2.4",
                    )
                )
                continue

            # 2. Vérification du dernier contrôle archivé (validation humaine en Menu 2.4)
            dernier = conn.execute(
                """
                SELECT date_controle, ecart, est_conforme
                FROM controles_bancaires
                WHERE id_compte_banque = ? AND annee = ?
                ORDER BY id_controle DESC
                LIMIT 1;
                """,
                (id_cb, annee),
            ).fetchone()

            if not dernier:
                alertes.append(
                    _creer_alerte(
                        "concordance_banque_obsolete",
                        "INFO",
                        "Contrôle banque",
                        f"{cb['libelle']} : aucun contrôle de concordance archivé sur {annee} (Menu 2.4)",
                    )
                )
                continue

            ecart = arrondir_decimal(vers_decimal(dernier["ecart"]))
            if int(dernier["est_conforme"] or 0) == 0 or ecart != ZERO_DECIMAL:
                if ecart_direct == ZERO_DECIMAL:
                    alertes.append(
                        _creer_alerte(
                            "concordance_banque_obsolete",
                            "INFO",
                            "Contrôle à archiver",
                            f"{cb['libelle']} : concordance OK (0.00 €), pensez à archiver un contrôle (Menu 2.4)",
                        )
                    )
                else:
                    alertes.append(
                        _creer_alerte(
                            "concordance_banque_obsolete",
                            "ALERTE",
                            "Écart concordance",
                            f"{cb['libelle']} : dernier contrôle du {dernier['date_controle']} non conforme ({ecart:+.2f} €)",
                        )
                    )
                continue

            dt_ctrl = _parser_date_fr(dernier["date_controle"] or "")
            if dt_ctrl and (date_ref - dt_ctrl).days > seuil_jours:
                age = (date_ref - dt_ctrl).days
                alertes.append(
                    _creer_alerte(
                        "concordance_banque_obsolete",
                        "INFO",
                        "Contrôle ancien",
                        f"{cb['libelle']} : dernier contrôle de concordance date de {age} j ({dernier['date_controle'][:10]})",
                    )
                )
        return alertes
    finally:
        conn.close()


@enregistrer_controle(
    "immobilisations_coherence",
    "Vérifie la cohérence entre comptes 21xxx mouvementés, fiches d'immobilisations et plans d'amortissement.",
)
def controle_immobilisations_coherence(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Détecte les comptes 21xxx sans fiche immo et les plans d'amortissement incohérents."""
    conn = get_connection()
    try:
        # 1. Comptes 21xxx avec solde non nul sans aucune fiche immobilisation active
        rows_21 = conn.execute(
            """
            SELECT TRIM(m.id_compte) AS id_compte,
                   COALESCE(p.libelle, 'Immobilisation') AS libelle,
                   COALESCE(SUM(m.debit), 0.0) AS deb,
                   COALESCE(SUM(m.credit), 0.0) AS cred
            FROM mouvements m
            INNER JOIN operations o ON o.id_op = m.id_op
            LEFT JOIN plan_de_comptes p
                   ON p.id_compte = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ? AND TRIM(m.id_compte) LIKE '21%'
            GROUP BY TRIM(m.id_compte), p.libelle;
            """,
            (annee,),
        ).fetchall()

        immos = conn.execute(
            """
            SELECT id_immo, libelle, id_compte_immo, valeur_origine, duree_annees, statut
            FROM immobilisations;
            """
        ).fetchall()
        comptes_avec_fiche = {str(im["id_compte_immo"]).strip() for im in immos}

        alertes: list[dict] = []
        for r in rows_21:
            solde = arrondir_decimal(vers_decimal(r["deb"]) - vers_decimal(r["cred"]))
            id_cpt = str(r["id_compte"]).strip()
            if solde > ZERO_DECIMAL and id_cpt not in comptes_avec_fiche:
                alertes.append(
                    _creer_alerte(
                        "immobilisations_coherence",
                        "ALERTE",
                        "Immo sans fiche",
                        f"{id_cpt} ({r['libelle']}) : solde {solde:.2f} € sans fiche dans Gestion de l'actif (1.5.1)",
                        compte=id_cpt,
                    )
                )

        # 2. Plans d'amortissement dont la somme des annuités diffère de valeur_origine
        for im in immos:
            if im["statut"] == "SORTI" or int(im["duree_annees"] or 0) <= 0:
                continue
            row_sum = conn.execute(
                """
                SELECT COALESCE(SUM(montant_annuite), 0.0) AS total_ann
                FROM amortissements_plan
                WHERE id_immo = ? AND statut != 'ANNULE';
                """,
                (im["id_immo"],),
            ).fetchone()
            val_orig = arrondir_decimal(vers_decimal(im["valeur_origine"]))
            tot_ann = arrondir_decimal(vers_decimal(row_sum["total_ann"] if row_sum else 0))
            ecart = arrondir_decimal(val_orig - tot_ann)
            if ecart != ZERO_DECIMAL:
                alertes.append(
                    _creer_alerte(
                        "immobilisations_coherence",
                        "ALERTE",
                        "Plan amort. incohérent",
                        f"Immo '{im['libelle']}' ({im['id_compte_immo']}) : somme plan {tot_ann:.2f} € != origine {val_orig:.2f} €",
                        compte=str(im["id_compte_immo"]).strip(),
                    )
                )
        return alertes
    finally:
        conn.close()


@enregistrer_controle(
    "rupture_sequence_pieces",
    "Détecte les trous non expliqués dans la numérotation séquentielle num_piece de l'exercice (contrôle FEC).",
)
def controle_rupture_sequence_pieces(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie la continuité 1..N des numéros de pièce de l'exercice (hors suppressions tracées en audit)."""
    import re

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT num_piece FROM operations WHERE annee = ? ORDER BY num_piece ASC;",
            (annee,),
        ).fetchall()
        audit_rows = conn.execute(
            """
            SELECT details FROM journal_audit
            WHERE annee = ? AND action = 'SUPPR_PIECE';
            """,
            (annee,),
        ).fetchall()
    finally:
        conn.close()

    nums = [int(r["num_piece"]) for r in rows if r["num_piece"] is not None]
    if not nums:
        return []

    supprimes_audites: set[int] = set()
    for ar in audit_rows:
        txt = str(ar["details"] or "")
        m_piece = re.search(r"pièce\s*#(\d+)", txt, flags=re.IGNORECASE)
        if m_piece:
            supprimes_audites.add(int(m_piece.group(1)))
            continue
        # Rétrocompatibilité avec les anciennes entrées "Suppression opération #N (exercice YYYY)"
        m_op = re.search(r"opération\s*#(\d+)", txt, flags=re.IGNORECASE)
        if m_op:
            supprimes_audites.add(int(m_op.group(1)))

    attendus = set(range(1, max(nums) + 1))
    manquants = sorted(attendus - set(nums) - supprimes_audites)
    if not manquants:
        return []

    apercu = ", ".join(f"#{n}" for n in manquants[:5])
    if len(manquants) > 5:
        apercu += f" (+{len(manquants) - 5})"
    return [
        _creer_alerte(
            "rupture_sequence_pieces",
            "INFO",
            "Rupture num_piece",
            f"{len(manquants)} numéro(s) de pièce manquant(s) non tracé(s) sur {annee} : {apercu}",
        )
    ]


@enregistrer_controle(
    "equilibre_bilan_global",
    "Vérifie le bouclage comptable global du Bilan (Total Actif == Total Passif à 0,00 €).",
)
def controle_equilibre_bilan_global(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie que le Bilan comptable de l'exercice boucle exactement à 0,00 €."""
    from modules.analyse.bilan_data import calculer_bilan

    try:
        bilan = calculer_bilan(annee=annee)
    except Exception:
        return []

    ctrl = bilan.get("controle")
    if not ctrl:
        return []
    ecart = arrondir_decimal(vers_decimal(ctrl.get("ecart", 0)))
    if ecart == ZERO_DECIMAL:
        return []
    return [
        _creer_alerte(
            "equilibre_bilan_global",
            "ERREUR",
            "Bilan déséquilibré",
            f"Écart Actif / Passif de {ecart:+.2f} € sur l'exercice {annee} (vérifier Menu 3.3)",
        )
    ]


@enregistrer_controle(
    "rapatriement_enveloppes_livret",
    "Alerte lorsque le montant net à transférer entre le livret et le compte courant dépasse le seuil XML.",
)
def controle_rapatriement_enveloppes_livret(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie le seuil d'alerte (100 € par défaut) des enveloppes livret (config/enveloppes_livret.xml)."""
    from modules.banque.enveloppes_data import calculer_etat_enveloppes

    try:
        etat = calculer_etat_enveloppes(annee=annee)
    except Exception:
        return []

    if not etat["seuil_depasse"]:
        return []

    net = etat["total_net"]
    cc = etat["compte_courant"]
    seuil = etat["seuil_alerte"]
    nb = etat["nb_a_transferer"]
    if net > ZERO_DECIMAL:
        sens_txt = f"Livret -> {cc} : +{net:.2f} € à rapatrier"
    else:
        sens_txt = f"{cc} -> Livret : {abs(net):.2f} € à reverser"
    return [
        _creer_alerte(
            "rapatriement_enveloppes_livret",
            "ALERTE",
            "Transfert livret",
            f"{sens_txt} ({nb} enveloppe(s), seuil {seuil:.2f} € — Menu 1.1.3)",
            compte=cc,
        )
    ]


@enregistrer_controle(
    "derives_budget_imputation",
    "Détecte les gros écarts Réalisé vs Budget par compte (revue analytique des erreurs d'imputation).",
)
def controle_derives_budget_imputation(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Compare le réalisé cumulé (1..mois_ref) au budget mensuel pour repérer les imputations suspectes."""
    if annee > date_ref.year:
        return []
    mois_ref = date_ref.month if annee == date_ref.year else 12

    try:
        seuil_pct = Decimal(str(params.get("seuil_pct", "100")))
    except Exception:
        seuil_pct = Decimal("100")
    try:
        seuil_euros = arrondir_decimal(params.get("seuil_euros", "100"))
    except Exception:
        seuil_euros = Decimal("100.00")
    try:
        seuil_hors_budget = arrondir_decimal(params.get("seuil_hors_budget", "150"))
    except Exception:
        seuil_hors_budget = Decimal("150.00")
    try:
        max_alertes = max(1, int(params.get("max_alertes", 5)))
    except Exception:
        max_alertes = 5

    conn = get_connection()
    try:
        # 1. Actif uniquement si un budget mensuel existe réellement sur l'exercice
        nb_b = conn.execute(
            """
            SELECT COUNT(*) AS n
            FROM budget_lignes
            WHERE annee = ? AND mois BETWEEN 1 AND 12 AND montant > 0;
            """,
            (annee,),
        ).fetchone()["n"]
        if int(nb_b) == 0:
            return []

        # 2. Cumul prévu 1..mois_ref par compte (5 chiffres)
        prevu_rows = conn.execute(
            """
            SELECT TRIM(id_compte) AS id_compte, COALESCE(SUM(montant), 0.0) AS total_prevu
            FROM budget_lignes
            WHERE annee = ? AND mois BETWEEN 1 AND ?
            GROUP BY TRIM(id_compte);
            """,
            (annee, mois_ref),
        ).fetchall()
        prevu_par_cpt = {
            str(r["id_compte"]): arrondir_decimal(r["total_prevu"]) for r in prevu_rows
        }

        # 3. Cumul réalisé 1..mois_ref sur charges (6xxxx hors 68xxx) et produits (7xxxx hors 78xxx)
        reel_rows = conn.execute(
            """
            SELECT
                TRIM(m.id_compte) AS id_compte,
                COALESCE(p.libelle, '') AS libelle,
                COALESCE(SUM(m.debit), 0.0) AS tot_d,
                COALESCE(SUM(m.credit), 0.0) AS tot_c
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            LEFT JOIN plan_de_comptes p
                ON TRIM(p.id_compte) = TRIM(m.id_compte) AND p.annee = o.annee
            WHERE o.annee = ?
              AND COALESCE(o.type_op, 'COURANTE') NOT IN ('OUVERTURE', 'CLOTURE')
              AND CAST(substr(o.date_op, 4, 2) AS INTEGER) BETWEEN 1 AND ?
              AND (
                  (TRIM(m.id_compte) LIKE '6%' AND TRIM(m.id_compte) NOT LIKE '68%')
                  OR (TRIM(m.id_compte) LIKE '7%' AND TRIM(m.id_compte) NOT LIKE '78%')
              )
            GROUP BY TRIM(m.id_compte), COALESCE(p.libelle, '');
            """,
            (annee, mois_ref),
        ).fetchall()
    finally:
        conn.close()

    suspects: list[tuple[Decimal, dict]] = []
    for r in reel_rows:
        cpt = str(r["id_compte"])
        lib = str(r["libelle"] or "").strip()
        tot_d = arrondir_decimal(r["tot_d"])
        tot_c = arrondir_decimal(r["tot_c"])
        realise = (tot_d - tot_c) if cpt.startswith("6") else (tot_c - tot_d)
        if realise <= ZERO_DECIMAL:
            continue

        prevu = prevu_par_cpt.get(cpt, ZERO_DECIMAL)
        nom_cpt = f"{cpt} ({lib[:26]})" if lib else cpt

        if prevu > ZERO_DECIMAL:
            ecart = arrondir_decimal(realise - prevu)
            pct = (ecart / prevu) * Decimal("100")
            if ecart >= seuil_euros and pct >= seuil_pct:
                suspects.append(
                    (
                        ecart,
                        _creer_alerte(
                            "derives_budget_imputation",
                            "INFO",
                            "Dérive budget",
                            f"{nom_cpt} : {realise:.2f} € vs budget {prevu:.2f} € (+{pct:.0f} %, +{ecart:.2f} €) — vérifier imputation",
                            compte=cpt,
                        ),
                    )
                )
        else:
            if realise >= seuil_hors_budget:
                suspects.append(
                    (
                        realise,
                        _creer_alerte(
                            "derives_budget_imputation",
                            "INFO",
                            "Dérive budget",
                            f"{nom_cpt} : {realise:.2f} € hors budget (prévu 0.00 €) — vérifier imputation",
                            compte=cpt,
                        ),
                    )
                )

    suspects.sort(key=lambda item: item[0], reverse=True)
    return [alerte for _, alerte in suspects[:max_alertes]]


@enregistrer_controle(
    "imputations_tiers_atypiques",
    "Détecte les écritures où un tiers est imputé isolément sur un compte inhabituel par rapport à son historique.",
)
def controle_imputations_tiers_atypiques(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Signale les mouvements sur l'exercice où un tiers (hors Divers) est utilisé <= seuil_isole fois sur un compte alors qu'il a >= min_habituels mouvements sur un autre compte."""
    min_habituels = max(2, _param_int(params, "min_habituels", 3))
    seuil_isole = max(1, _param_int(params, "seuil_isole", 1))
    max_alertes = max(1, _param_int(params, "max_alertes", 10))

    conn = get_connection()
    cursor = conn.cursor()
    try:
        # 1. Compter les occurrences par (partenaire, compte) tous exercices confondus
        cursor.execute(
            """
            SELECT mp.id_partenaire, r.nom, m.id_compte, COUNT(mp.id_mouvement) AS nb
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN repertoire_tiers r ON mp.id_partenaire = r.id_partenaire
            WHERE r.est_divers = 0 AND r.actif = 1
            GROUP BY mp.id_partenaire, r.nom, m.id_compte;
            """
        )
        histo_par_tiers: dict[int, dict] = {}
        for r in cursor.fetchall():
            pid = int(r["id_partenaire"])
            entry = histo_par_tiers.setdefault(
                pid, {"nom": str(r["nom"]), "comptes": {}}
            )
            entry["comptes"][str(r["id_compte"])] = int(r["nb"])

        # Identifier les paires (id_partenaire, id_compte_isole) suspectes
        couples_suspects: dict[tuple[int, str], tuple[str, str, int]] = {}
        for pid, info in histo_par_tiers.items():
            comptes = info["comptes"]
            if len(comptes) < 2:
                continue
            cpt_principal, nb_principal = max(comptes.items(), key=lambda kv: kv[1])
            if nb_principal < min_habituels:
                continue
            for cpt, nb in comptes.items():
                if cpt != cpt_principal and nb <= seuil_isole:
                    couples_suspects[(pid, cpt)] = (info["nom"], cpt_principal, nb_principal)

        if not couples_suspects:
            return []

        # 2. Retrouver les pièces correspondantes sur l'exercice actif
        cursor.execute(
            """
            SELECT mp.id_partenaire, m.id_compte, o.num_piece, o.date_op, o.libelle
            FROM mouvements_partenaires mp
            JOIN mouvements m ON mp.id_mouvement = m.id_mouvement
            JOIN operations o ON m.id_op = o.id_op
            WHERE o.annee = ?
            ORDER BY o.num_piece DESC;
            """,
            (int(annee),),
        )
        alertes: list[dict] = []
        for r in cursor.fetchall():
            cle = (int(r["id_partenaire"]), str(r["id_compte"]))
            if cle not in couples_suspects:
                continue
            nom_t, cpt_hab, nb_hab = couples_suspects[cle]
            alertes.append(
                _creer_alerte(
                    "imputations_tiers_atypiques",
                    "ALERTE",
                    f"Imputation atypique ({nom_t})",
                    f"OP N°{r['num_piece']} ({r['date_op']}) sur {r['id_compte']} — habituellement sur {cpt_hab} ({nb_hab}×)",
                    compte=str(r["id_compte"]),
                )
            )
            if len(alertes) >= max_alertes:
                break
        return alertes
    finally:
        conn.close()


@enregistrer_controle(
    "mouvements_sans_tiers",
    "Signale les mouvements courants de classes 4, 6 et 7 sans tiers renseigné sur l'exercice actif.",
)
def controle_mouvements_sans_tiers(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Compte les mouvements d'opérations courantes sur les classes 4, 6 et 7 non associés à un tiers."""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT COUNT(*) AS nb_mvts, COUNT(DISTINCT m.id_op) AS nb_ops
            FROM mouvements m
            JOIN operations o ON m.id_op = o.id_op
            LEFT JOIN mouvements_partenaires mp ON mp.id_mouvement = m.id_mouvement
            WHERE o.annee = ?
              AND o.type_op = 'COURANTE'
              AND substr(m.id_compte, 1, 1) IN ('4', '6', '7')
              AND (m.debit > 0 OR m.credit > 0)
              AND mp.id_mouvement IS NULL;
            """,
            (int(annee),),
        )
        row = cursor.fetchone()
        nb_mvts = int(row["nb_mvts"] or 0) if row else 0
        nb_ops = int(row["nb_ops"] or 0) if row else 0
        if nb_mvts == 0:
            return []
        return [
            _creer_alerte(
                "mouvements_sans_tiers",
                "INFO",
                f"{nb_mvts} mouvement(s) 4/6/7 sans tiers",
                f"Répartis sur {nb_ops} opération(s) courante(s) de {annee} — utilisez [P] au Journal pour les renseigner.",
            )
        ]
    finally:
        conn.close()


@enregistrer_controle(
    "budget_vs_abonnements",
    "Signale les comptes dont le budget annuel prévu (12 mois) est inférieur au total des échéances d'abonnements.",
)
def controle_budget_vs_abonnements(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Compare par compte budgétaire le total annuel des échéances d'abonnements au budget annuel saisi.

    Règle asymétrique sans faux positif :
    - Budget >= Échéances d'abonnements : conforme (l'utilisateur reste libre d'ajouter une marge).
    - Budget < Échéances d'abonnements (au-delà de `tolerance_euros`) : alerte de sous-budgétisation.
    """
    from modules.analyse.budget_data import (
        calculer_suivi_budget,
        charger_echeances_abonnements_exercice,
    )

    try:
        tolerance = arrondir_decimal(float(params.get("tolerance_euros", 5.0)))
    except (TypeError, ValueError):
        tolerance = arrondir_decimal(5.0)
    if tolerance < ZERO_DECIMAL:
        tolerance = ZERO_DECIMAL

    ech_data = charger_echeances_abonnements_exercice(int(annee))
    if not ech_data["details"]:
        return []

    suivi = calculer_suivi_budget(
        annee=int(annee),
        date_debut=f"01/01/{int(annee)}",
        date_fin=f"31/12/{int(annee)}",
    )
    prevu_par_compte: dict[str, Decimal] = {}
    libelle_par_compte: dict[str, str] = {}
    for ligne in suivi["lignes"]:
        if ligne["type"] != "rubrique" or ligne.get("sens") == "SOLDE_OUVERTURE":
            continue
        for c in ligne.get("details_comptes", []):
            cpt = c["id_compte"]
            prevu_par_compte[cpt] = arrondir_decimal(
                prevu_par_compte.get(cpt, ZERO_DECIMAL) + arrondir_decimal(c["prevu"])
            )
            libelle_par_compte[cpt] = c.get("libelle_compte", "")

    abos_par_compte: dict[str, Decimal] = {}
    for (_, cpt), info in ech_data["details"].items():
        if info["total_annuel"] > ZERO_DECIMAL:
            abos_par_compte[cpt] = arrondir_decimal(
                abos_par_compte.get(cpt, ZERO_DECIMAL) + info["total_annuel"]
            )

    alertes: list[dict] = []
    for cpt in sorted(abos_par_compte.keys()):
        tot_abo = abos_par_compte[cpt]
        tot_bud = prevu_par_compte.get(cpt, ZERO_DECIMAL)
        manque = arrondir_decimal(tot_abo - tot_bud)
        if manque > tolerance:
            lib = libelle_par_compte.get(cpt, "")
            lib_aff = f" ({lib})" if lib else ""
            alertes.append(
                _creer_alerte(
                    "budget_vs_abonnements",
                    "ALERTE",
                    f"Sous-budgétisation abonnement sur {cpt}{lib_aff}",
                    f"Budget annuel effectif {float(tot_bud):.2f} € < Échéances {float(tot_abo):.2f} € "
                    f"(manque {float(manque):.2f} € sur {annee}).",
                    compte=cpt,
                )
            )
    return alertes


@enregistrer_controle(
    "alignement_budget_tresorerie",
    "Vérifie l'alignement permanent entre la comptabilité budgétaire, les échéanciers d'abonnements et la trésorerie réelle.",
)
def controle_alignement_budget_tresorerie(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Détecte tout désalignement entre Budget, Échéanciers d'abonnements et Trésorerie réelle."""
    from modules.analyse.budget_data import controler_alignement_budget_tresorerie

    res = controler_alignement_budget_tresorerie(annee=int(annee))
    alertes: list[dict] = []

    if abs(res["ecart_bouclage_treso"]) >= Decimal("0.01"):
        alertes.append(
            _creer_alerte(
                "alignement_budget_tresorerie",
                "ERREUR",
                f"Désalignement Budget / Trésorerie ({float(res['ecart_bouclage_treso']):+.2f} €)",
                f"Tréso calculée ({float(res['treso_attendue_fin']):.2f} €) ≠ "
                f"Solde réel trésorerie ({float(res['solde_reel_treso']):.2f} €) sur {annee}.",
            )
        )

    for anom in res["anomalies_echeances"]:
        cpts_str = ", ".join(anom["comptes"])
        alertes.append(
            _creer_alerte(
                "alignement_budget_tresorerie",
                "ALERTE",
                f"Échéance non alignée Tréso/Budget : {anom['libelle']} ({anom['nom_mois']})",
                f"Impact budget {float(anom['impact_budget']):+.2f} € ≠ Impact tréso "
                f"{float(anom['impact_treso']):+.2f} € (écart {float(anom['ecart']):+.2f} €, comptes : {cpts_str}).",
            )
        )

    if res["nb_abonnements_actifs_sans_echeances"] > 0:
        nb = res["nb_abonnements_actifs_sans_echeances"]
        alertes.append(
            _creer_alerte(
                "alignement_budget_tresorerie",
                "INFO",
                f"{nb} abonnement(s) actif(s) sans échéance sur {annee}",
                f"Ouvrez le module Échéanciers (Menu 4.1) pour générer les échéances {annee} avant de finaliser le budget.",
            )
        )

    return alertes


@enregistrer_controle(
    "paies_en_attente",
    "Signale les bulletins de paie mensuels attendus (import PDF ou validation d'échéance en attente).",
)
def controle_paies_en_attente(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Détecte les échéances d'abonnements de paie A_VENIR échues ou imminentes à importer/valider."""
    from modules.comptabilite.abonnements_data import lister_echeances_abonnement
    from modules.comptabilite.paie_data import NUM_VERS_MOIS_FR, lister_abonnements_paie

    try:
        anticipation = max(0, int(params.get("anticipation_jours", 0)))
    except (TypeError, ValueError):
        anticipation = 0

    abos_paie = lister_abonnements_paie(annee=int(annee))
    if not abos_paie:
        return []

    alertes: list[dict] = []
    for abo in abos_paie:
        echeances = lister_echeances_abonnement(int(abo["id_abonnement"]), annee=int(annee))
        for ech in echeances:
            if ech.get("statut") != "A_VENIR":
                continue
            if float(ech.get("montant") or 0.0) <= 0.0:
                continue
            dt_ech = _parser_date_fr(ech.get("date_echeance"))
            if dt_ech is None:
                continue
            nom_mois = NUM_VERS_MOIS_FR.get(int(ech["mois"]), str(ech["mois"]))
            if dt_ech <= date_ref:
                alertes.append(
                    _creer_alerte(
                        "paies_en_attente",
                        "ALERTE",
                        f"Paie à importer / valider : {abo['libelle']} ({nom_mois} {annee})",
                        f"Échéance du {ech['date_echeance']} en attente — importez le PDF via Menu 4.1 [P] ou validez l'échéance.",
                    )
                )
            elif anticipation > 0 and (dt_ech - date_ref).days <= anticipation:
                alertes.append(
                    _creer_alerte(
                        "paies_en_attente",
                        "INFO",
                        f"Paie bientôt attendue : {abo['libelle']} ({nom_mois} {annee})",
                        f"Versement prévu le {ech['date_echeance']} — pensez à importer le bulletin PDF (Menu 4.1 [P]).",
                    )
                )

    return alertes


@enregistrer_controle(
    "bareme_ir_obsolete",
    "Rappelle de mettre à jour le barème de l'impôt sur le revenu (config/impot_revenu.xml) lors d'un nouvel exercice.",
)
def controle_bareme_ir_obsolete(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie que config/impot_revenu.xml couvre bien l'exercice actif (rappel Loi de Finances)."""
    from modules.analyse.impot_revenu_data import (
        alerte_bareme_obsolete,
        charger_config_ir_xml,
    )

    try:
        cfg = charger_config_ir_xml()
    except Exception:
        return []

    msg = alerte_bareme_obsolete(int(annee), cfg)
    if not msg:
        return []
    return [
        _creer_alerte(
            "bareme_ir_obsolete",
            "ALERTE",
            f"Barème Impôt sur le revenu à actualiser pour {annee}",
            msg,
        )
    ]


@enregistrer_controle(
    "emprunts_plan_pluriannuel",
    "Vérifie que l'à-nouveau [AN] de chaque compte d'emprunt (16*) correspond au capital restant de son plan pluriannuel XML.",
)
def controle_emprunts_plan_pluriannuel(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Compare le solde [AN] des comptes 16* au total capital restant dans abonnements_plan_pluriannuel."""
    try:
        tol = arrondir_decimal(float(params.get("tolerance_euros", 0.05)))
    except (TypeError, ValueError):
        tol = Decimal("0.05")

    conn = get_connection()
    try:
        cur = conn.cursor()
        # Ne rien lever tant qu'aucune pièce d'ouverture [AN] n'existe sur l'exercice
        nb_an = int(
            cur.execute(
                "SELECT COUNT(*) FROM operations WHERE annee = ? AND type_op = 'OUVERTURE';",
                (int(annee),),
            ).fetchone()[0]
        )
        if nb_an == 0:
            return []

        rows_plan = cur.execute(
            """
            SELECT
                TRIM(app.id_compte) AS id_compte,
                MIN(app.annee) AS an_min,
                MAX(app.annee) AS an_max,
                COUNT(*) AS nb_ech,
                SUM(app.debit - app.credit) AS capital_plan
            FROM abonnements_plan_pluriannuel app
            INNER JOIN abonnements a ON a.id_abonnement = app.id_abonnement
            WHERE a.actif = 1
              AND TRIM(app.id_compte) LIKE '16%'
              AND app.annee >= ?
            GROUP BY TRIM(app.id_compte)
            ORDER BY TRIM(app.id_compte) ASC;
            """,
            (int(annee),),
        ).fetchall()
        if not rows_plan:
            return []

        alertes: list[dict] = []
        for rp in rows_plan:
            cpt = str(rp["id_compte"])
            cap_plan = arrondir_decimal(rp["capital_plan"] or 0.0)
            row_an = cur.execute(
                """
                SELECT COALESCE(SUM(m.credit - m.debit), 0.0) AS solde_an
                FROM mouvements m
                INNER JOIN operations o ON o.id_op = m.id_op
                WHERE o.annee = ?
                  AND o.type_op = 'OUVERTURE'
                  AND TRIM(m.id_compte) = ?;
                """,
                (int(annee), cpt),
            ).fetchone()
            solde_an = arrondir_decimal(row_an["solde_an"] if row_an else 0.0)
            ecart = arrondir_decimal(solde_an - cap_plan)
            if abs(ecart) > tol:
                sev = "ERREUR" if abs(ecart) >= Decimal("100.00") else "ALERTE"
                alertes.append(
                    _creer_alerte(
                        "emprunts_plan_pluriannuel",
                        sev,
                        f"Emprunt {cpt} : écart [AN] vs plan XML ({ecart:+.2f} €)",
                        (
                            f"À-nouveau [AN] {annee} = {solde_an:.2f} € vs capital restant dans le plan "
                            f"pluriannuel ({rp['an_min']}–{rp['an_max']}, {rp['nb_ech']} éch.) = "
                            f"{cap_plan:.2f} € (écart {ecart:+.2f} €)."
                        ),
                        compte=cpt,
                        cle_empreinte=f"{cpt}|{annee}|{ecart:.2f}",
                    )
                )
        return alertes
    except Exception:
        return []
    finally:
        conn.close()


@enregistrer_controle(
    "tresorerie_courante_previsionnelle",
    "Alerte si le budget 12 mois + reliquats fait passer la trésorerie courante (512/53 hors enveloppes 517) sous le seuil.",
)
def controle_tresorerie_courante_previsionnelle(
    annee: int, date_ref: date, params: dict
) -> list[dict]:
    """Vérifie mois par mois que treso_courant_fin_mois reste >= seuil_euros (défaut 0.00 €)."""
    try:
        seuil = arrondir_decimal(float(params.get("seuil_euros", 0.0)))
    except (TypeError, ValueError):
        seuil = ZERO_DECIMAL

    conn = get_connection()
    try:
        cur = conn.cursor()
        nb_ops = int(
            cur.execute(
                "SELECT COUNT(*) FROM operations WHERE annee = ?;",
                (int(annee),),
            ).fetchone()[0]
        )
        if nb_ops == 0:
            return []

        nb_bud = int(
            cur.execute(
                "SELECT COUNT(*) FROM budget_lignes WHERE annee = ? AND mois BETWEEN 1 AND 12;",
                (int(annee),),
            ).fetchone()[0]
        )
        nb_rep = int(
            cur.execute(
                "SELECT COUNT(*) FROM reports_budget WHERE annee_cible = ?;",
                (int(annee),),
            ).fetchone()[0]
        )
        if nb_bud == 0 and nb_rep == 0:
            return []
    except Exception:
        return []
    finally:
        conn.close()

    from modules.analyse.budget_data import calculer_synthese_12_mois

    try:
        synth = calculer_synthese_12_mois(int(annee))
    except Exception:
        return []

    mois_alerte: list[tuple[str, Decimal]] = []
    min_val: Decimal | None = None
    for m in synth.get("mois", []):
        val_c = arrondir_decimal(m.get("treso_courant_fin_mois", ZERO_DECIMAL))
        if val_c < seuil:
            mois_alerte.append((str(m.get("nom_court") or f"M{m.get('mois')}"), val_c))
            if min_val is None or val_c < min_val:
                min_val = val_c

    if not mois_alerte or min_val is None:
        return []

    sev = "ERREUR" if min_val < ZERO_DECIMAL else "ALERTE"
    extrait = ", ".join(f"{nom}: {val:.2f} €" for nom, val in mois_alerte[:4])
    if len(mois_alerte) > 4:
        extrait += f" (+{len(mois_alerte) - 4} autre(s))"

    titre = (
        f"Trésorerie courante prévisionnelle négative ({len(mois_alerte)} mois, min {min_val:.2f} €)"
        if min_val < ZERO_DECIMAL
        else f"Trésorerie courante prévisionnelle < {seuil:.2f} € ({len(mois_alerte)} mois, min {min_val:.2f} €)"
    )
    detail = (
        f"Mois sous le seuil ({seuil:.2f} €, hors enveloppes 517) : {extrait}. "
        "Vérifiez Menu 4.3 (touche [D]) et vos reliquats (Menu 4.5)."
    )
    return [
        _creer_alerte(
            "tresorerie_courante_previsionnelle",
            sev,
            titre,
            detail,
            cle_empreinte=f"{annee}|{len(mois_alerte)}|{min_val:.2f}",
        )
    ]


def lister_controles_disponibles() -> list[dict]:
    """Retourne la liste des contrôles enregistrés (id et description)."""
    return [
        {"id": info["id"], "description": info["description"]}
        for info in REGISTRE_CONTROLES.values()
    ]


def lister_acquittements_controles(annee: int | None = None) -> list[dict]:
    """Retourne la liste des alertes acquittées sur l'exercice."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id_acquittement, annee, controle_id, empreinte, titre, detail,
                   motif, date_acquittement, agent
            FROM controles_acquittements
            WHERE annee = ?
            ORDER BY id_acquittement DESC;
            """,
            (ex_cible,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def acquitter_alerte_controle(
    alerte: dict,
    motif: str = "",
    annee: int | None = None,
) -> tuple[bool, str]:
    """Acquitte une alerte précise (faux positif vérifié) afin qu'elle ne soit plus levée."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    cid = str(alerte.get("controle_id") or "").strip()
    if not cid:
        return False, "Alerte invalide (controle_id manquant)."
    if cid in CONTROLES_NON_ACQUITTABLES:
        return (
            False,
            f"REFUS : le contrôle critique '{cid}' ne peut pas être acquitté — l'erreur doit être corrigée.",
        )
    empreinte = str(alerte.get("empreinte") or "").strip() or calculer_empreinte_alerte(
        controle_id=cid,
        titre=str(alerte.get("titre") or ""),
        detail=str(alerte.get("detail") or ""),
        compte=str(alerte.get("compte") or ""),
    )
    titre = str(alerte.get("titre") or "").strip()
    detail = str(alerte.get("detail") or "").strip()
    motif_propre = str(motif or "").strip()[:180]
    horodatage = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    agent = session.obtenir_utilisateur_actif() or "admin"

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT OR REPLACE INTO controles_acquittements
            (annee, controle_id, empreinte, titre, detail, motif, date_acquittement, agent)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (ex_cible, cid, empreinte, titre, detail, motif_propre, horodatage, agent),
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de l'acquittement : {exc}"
    finally:
        conn.close()

    try:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "COMPTABILITE",
            "ACQUITTEMENT_CONTROLE",
            f"[{cid}] {titre} — {detail[:80]}"
            + (f" (Motif: {motif_propre})" if motif_propre else ""),
        )
    except Exception:
        pass
    return True, "Alerte acquittée (masquée du Tableau de bord)."


def reactiver_alerte_controle(
    id_acquittement: int | None = None,
    controle_id: str = "",
    empreinte: str = "",
    annee: int | None = None,
) -> tuple[bool, str]:
    """Réactive une alerte précédemment acquittée."""
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        if id_acquittement is not None:
            cur = conn.execute(
                "DELETE FROM controles_acquittements WHERE id_acquittement = ?;",
                (int(id_acquittement),),
            )
        else:
            cur = conn.execute(
                """
                DELETE FROM controles_acquittements
                WHERE annee = ? AND controle_id = ? AND empreinte = ?;
                """,
                (ex_cible, str(controle_id).strip(), str(empreinte).strip()),
            )
        nb = cur.rowcount
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"Erreur lors de la réactivation : {exc}"
    finally:
        conn.close()

    if nb <= 0:
        return False, "Acquittement introuvable."
    try:
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        enregistrer_audit(
            "COMPTABILITE",
            "REACTIVATION_CONTROLE",
            f"Réactivation d'une alerte acquittée (id={id_acquittement or empreinte}, ex={ex_cible}).",
        )
    except Exception:
        pass
    return True, "Alerte réactivée sur le Tableau de bord."


def executer_controles_comptables(
    annee: int | None = None,
    date_ref: date | None = None,
    config_controles: list[dict] | None = None,
    inclure_acquittees: bool = False,
) -> list[dict]:
    """Exécute les contrôles comptables actifs et retourne les alertes triées par gravité.

    Si `config_controles` est fourni (issu de config/tableau_bord.xml), seuls les
    contrôles actifs y figurant sont exécutés avec leurs paramètres XML.
    Sinon, tous les contrôles enregistrés dans REGISTRE_CONTROLES sont exécutés.
    Par défaut (`inclure_acquittees=False`), les alertes acquittées en BDD sont masquées.
    """
    ex_cible = int(annee) if annee is not None else int(session.obtenir_exercice_actif())
    dt_ref = date_ref if date_ref is not None else session.obtenir_date_du_jour()

    if config_controles is None:
        plan_execution = [
            {"id": cid, "actif": True, "params": {}}
            for cid in REGISTRE_CONTROLES.keys()
        ]
    else:
        plan_execution = list(config_controles)

    alertes: list[dict] = []
    for entree in plan_execution:
        if not entree.get("actif", True):
            continue
        cid = str(entree.get("id", "")).strip()
        meta = REGISTRE_CONTROLES.get(cid)
        if not meta:
            continue
        params = dict(entree.get("params") or {})
        try:
            alertes.extend(meta["fonction"](ex_cible, dt_ref, params))
        except Exception as exc:
            alertes.append(
                _creer_alerte(
                    cid,
                    "ALERTE",
                    f"Erreur contrôle ({cid})",
                    f"Impossible d'exécuter le contrôle : {exc}",
                )
            )

    # Appliquer les acquittements enregistrés sur l'exercice
    try:
        acqs = {
            (str(a["controle_id"]), str(a["empreinte"])): a
            for a in lister_acquittements_controles(ex_cible)
        }
    except Exception:
        acqs = {}

    alertes_filtrees: list[dict] = []
    for al in alertes:
        cid = str(al.get("controle_id") or "")
        emp = str(al.get("empreinte") or "")
        acq = acqs.get((cid, emp))
        if acq and cid not in CONTROLES_NON_ACQUITTABLES:
            al["est_acquittee"] = True
            al["id_acquittement"] = int(acq["id_acquittement"])
            al["motif_acquittement"] = str(acq.get("motif") or "")
            al["date_acquittement"] = str(acq.get("date_acquittement") or "")
            al["agent_acquittement"] = str(acq.get("agent") or "")
            if not inclure_acquittees:
                continue
        alertes_filtrees.append(al)

    alertes_filtrees.sort(
        key=lambda a: (
            1 if a.get("est_acquittee") else 0,
            ORDRE_SEVERITE.get(a["severite"], 9),
            a["titre"],
            a["detail"],
        )
    )
    return alertes_filtrees
