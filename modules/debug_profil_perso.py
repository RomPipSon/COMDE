"""Extraction et calibration d'un profil comptable personnalisé pour le seeder Debug.

Lit dynamiquement un Pack XML de référentiels (`referentiels_*.xml`) et, en option,
un classeur LibreOffice Calc (`.ods`) d'un exercice précédent afin d'alimenter
le mode « Personnalisé » du générateur de base de test réaliste & Défi d'audit
sans jamais stocker de données personnelles dans le code source.
"""

from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile

from utils.montants import ZERO_DECIMAL, arrondir_decimal, vers_decimal

_NS_ODS = {
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}

_MAP_MOYEN_PAIEMENT_ODS = {
    "CBR": "Carte bancaire",
    "CBL": "Carte bancaire",
    "CB": "Carte bancaire",
    "PRV_BQ": "Prélèvement",
    "PRLV": "Prélèvement",
    "VRMT": "Virement",
    "VIR": "Virement",
    "LIQD": "Espèces",
    "CHQR": "Chèque",
    "CHQ": "Chèque",
}


def _to_float(valeur) -> float:
    return float(arrondir_decimal(valeur))


def _parser_montant_fr(texte: str) -> Decimal | None:
    """Convertit une cellule monétaire française ('1 234,56 €') en Decimal."""
    if not texte:
        return None
    brut = (
        str(texte)
        .replace("\xa0", "")
        .replace(" ", "")
        .replace("€", "")
        .replace(",", ".")
        .strip()
    )
    if not brut:
        return None
    try:
        return arrondir_decimal(vers_decimal(brut))
    except Exception:
        return None


def _lire_lignes_feuille_ods(
    chemin_ods: str, noms_feuilles: tuple[str, ...], max_cols: int = 16
) -> dict[str, list[list[str]]]:
    """Lit les lignes textuelles des feuilles demandées d'un fichier .ods (stdlib uniquement)."""
    cibles = {n.strip().upper(): n for n in noms_feuilles}
    resultat: dict[str, list[list[str]]] = {}
    if not chemin_ods or not os.path.isfile(chemin_ods):
        return resultat

    with zipfile.ZipFile(chemin_ods, "r") as zf:
        if "content.xml" not in zf.namelist():
            return resultat
        root = ET.fromstring(zf.read("content.xml"))

    for table in root.findall(".//table:table", _NS_ODS):
        nom_brut = table.attrib.get(
            "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}name", ""
        )
        cle = nom_brut.strip().upper()
        if cle not in cibles:
            continue
        lignes: list[list[str]] = []
        for row in table.findall("table:table-row", _NS_ODS):
            rep_row = int(
                row.attrib.get(
                    "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}number-rows-repeated",
                    "1",
                )
            )
            if rep_row > 50:
                continue
            vals: list[str] = []
            for cell in row.findall("table:table-cell", _NS_ODS):
                rep = int(
                    cell.attrib.get(
                        "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}number-columns-repeated",
                        "1",
                    )
                )
                txt = " ".join(
                    "".join(p.itertext()) for p in cell.findall("text:p", _NS_ODS)
                ).strip()
                if rep > max_cols and not txt:
                    break
                nb = min(rep, max(0, max_cols - len(vals)))
                if nb > 0:
                    vals.extend([txt] * nb)
                if len(vals) >= max_cols:
                    break
            while vals and not vals[-1]:
                vals.pop()
            if vals:
                for _ in range(min(rep_row, 5)):
                    lignes.append(list(vals))
        resultat[cibles[cle]] = lignes
    return resultat


def _normaliser_compte_5c(
    code_brut: str,
    map_ancien: dict[str, str],
    comptes_valides: set[str],
) -> str | None:
    """Convertit un numéro de compte (4 ou 5 chiffres) vers un compte imputable 5 chiffres valide."""
    c = str(code_brut or "").strip()
    if not c or not c.isdigit():
        return None
    if c in comptes_valides:
        return c
    if c in map_ancien and map_ancien[c] in comptes_valides:
        return map_ancien[c]
    if len(c) == 4 and f"{c}0" in comptes_valides:
        return f"{c}0"
    if len(c) == 3 and f"{c}00" in comptes_valides:
        return f"{c}00"
    return None


def _extraire_enveloppes_depuis_xml(root: ET.Element) -> list[dict]:
    """Extrait la configuration des enveloppes livret embarquée dans <configs_xml>."""
    enveloppes: list[dict] = []
    el_cfgs = root.find("configs_xml")
    if el_cfgs is None:
        return enveloppes
    for el_c in el_cfgs.findall("fichier_config"):
        if os.path.basename((el_c.attrib.get("nom") or "").strip()) != "enveloppes_livret.xml":
            continue
        contenu = (el_c.text or "").strip()
        if not contenu:
            continue
        try:
            r_env = ET.fromstring(contenu)
        except ET.ParseError:
            continue
        for el_e in r_env.findall("enveloppe"):
            if (el_e.attrib.get("actif") or "1").strip() == "0":
                continue
            cpt = (el_e.attrib.get("compte") or "").strip()
            charges_raw = (el_e.attrib.get("charges") or "").strip()
            excl_raw = (el_e.attrib.get("exclure") or "").strip()
            if not cpt or not charges_raw:
                continue
            enveloppes.append(
                {
                    "compte": cpt,
                    "charges": [x.strip() for x in charges_raw.split(",") if x.strip()],
                    "exclure": [x.strip() for x in excl_raw.split(",") if x.strip()],
                    "libelle": (el_e.attrib.get("libelle") or cpt).strip(),
                }
            )
    return enveloppes


def _extraire_paies_depuis_matrice(
    lignes_matrice: list[list[str]],
    map_ancien: dict[str, str],
    comptes_valides: set[str],
    compte_banque: str,
) -> list[dict]:
    """Extrait les modèles de paies mensuelles ventilées depuis la feuille MATRICE."""
    if not lignes_matrice:
        return []
    groupes: dict[str, list[tuple[str, Decimal, Decimal]]] = defaultdict(list)
    ordre_cles: list[str] = []

    for row in lignes_matrice:
        if len(row) < 8:
            continue
        cpt_brut = row[3].strip()
        if not cpt_brut.isdigit():
            continue
        commentaire = row[5].strip()
        if "PAIE" not in commentaire.upper():
            continue
        # Normaliser la clé (ex: "PAIE MENSUELLE AGENT A OK MAI..." -> "PAIE MENSUELLE AGENT A")
        m_paie = re.match(r"^(PAIE\s+MENSUELLE\s+\S+)", commentaire, re.IGNORECASE)
        cle = m_paie.group(1).upper() if m_paie else commentaire[:28].upper()

        cpt_5c = _normaliser_compte_5c(cpt_brut, map_ancien, comptes_valides)
        if not cpt_5c:
            continue
        deb = _parser_montant_fr(row[6]) or ZERO_DECIMAL
        cred = _parser_montant_fr(row[7]) or ZERO_DECIMAL
        if deb == ZERO_DECIMAL and cred == ZERO_DECIMAL:
            continue
        if cle not in groupes:
            ordre_cles.append(cle)
        groupes[cle].append((cpt_5c, deb, cred))

    paies: list[dict] = []
    for cle in ordre_cles:
        lignes = groupes[cle]
        if len(lignes) < 2:
            continue
        tot_d = sum((d for _, d, _ in lignes), ZERO_DECIMAL)
        tot_c = sum((c for _, _, c in lignes), ZERO_DECIMAL)
        # Rééquilibrer proprement sur 70110 / compte_banque si petit écart
        ecart = arrondir_decimal(tot_d - tot_c)
        lignes_propres: list[tuple[str, float, float]] = []
        montant_banque = ZERO_DECIMAL
        ajustement_70 = ZERO_DECIMAL
        for cpt, d, c in lignes:
            # Éviter qu'une régularisation créditrice sur un compte 6xxx ne mette
            # le compte à l'envers sur une base propre (on la reporte sur le 70xxx).
            if cpt.startswith("6") and c > ZERO_DECIMAL and d == ZERO_DECIMAL:
                ajustement_70 = arrondir_decimal(ajustement_70 + c)
                continue
            if cpt == compte_banque:
                montant_banque += d - c
            lignes_propres.append((cpt, _to_float(d), _to_float(c)))
        ecart_total = arrondir_decimal(ecart + ajustement_70)
        if abs(ecart_total) >= Decimal("0.01"):
            # Ajuster la ligne produit 70xxx si présente
            ajuste = False
            for idx, (cpt, d, c) in enumerate(lignes_propres):
                if cpt.startswith("70") and c > 0:
                    nv_c = arrondir_decimal(vers_decimal(c) + ecart_total)
                    if nv_c > ZERO_DECIMAL:
                        lignes_propres[idx] = (cpt, 0.0, _to_float(nv_c))
                        ajuste = True
                        break
            if not ajuste:
                continue
        if montant_banque <= ZERO_DECIMAL:
            continue
        paies.append(
            {
                "libelle": cle.title(),
                "libelle_banque": f"VIR {cle[:24]}",
                "jour": 26,
                "montant_banque": _to_float(montant_banque),
                "lignes": lignes_propres,
                "partenaire": "Employeur",
            }
        )
    return paies


def _extraire_soldes_rbe(
    lignes_rbe: list[list[str]],
    map_ancien: dict[str, str],
    comptes_valides: set[str],
) -> dict[str, Decimal]:
    """Extrait les soldes d'ouverture par compte 5 chiffres depuis RBE 2025."""
    soldes: dict[str, Decimal] = {}
    if not lignes_rbe:
        return soldes
    for row in lignes_rbe:
        # Format observé dans RBE 2025 :
        # colonnes Actif : [..., idx3=cpt, idx4=lib, idx5=montant]
        # colonnes Passif : [..., idx9=cpt, idx10=lib, idx11=montant]
        paires = []
        if len(row) >= 6:
            paires.append((row[3], row[5]))
        if len(row) >= 12:
            paires.append((row[9], row[11]))
        for cpt_brut, mnt_brut in paires:
            cpt_5c = _normaliser_compte_5c(cpt_brut, map_ancien, comptes_valides)
            if not cpt_5c:
                continue
            mnt = _parser_montant_fr(mnt_brut)
            if mnt is None or mnt <= ZERO_DECIMAL:
                continue
            soldes[cpt_5c] = arrondir_decimal(soldes.get(cpt_5c, ZERO_DECIMAL) + mnt)
    return soldes


def _extraire_calibrage_journal_ods(
    lignes_journal: list[list[str]],
    map_ancien: dict[str, str],
    comptes_valides: set[str],
    comptes_abonnements: set[str],
    compte_banque: str,
    compte_caisse: str,
) -> dict:
    """Calibre les dépenses variables, commerçants et retraits DAB depuis JOURNALEXT."""
    stats_comptes: dict[str, list[dict]] = defaultdict(list)
    partenaires_counter: Counter = Counter()
    montants_dab: list[Decimal] = []
    depenses_caisse: list[dict] = []
    pensions_par_compte: dict[str, list[Decimal]] = defaultdict(list)
    nb_mois_vus: set[str] = set()

    for row in lignes_journal[1:]:
        if len(row) < 8:
            continue
        periode = row[1].strip().upper()
        cpt_5c = _normaliser_compte_5c(row[3], map_ancien, comptes_valides)
        if not cpt_5c:
            continue
        if periode:
            nb_mois_vus.add(periode)
        comm = row[4].strip()
        deb = _parser_montant_fr(row[5]) or ZERO_DECIMAL
        cred = _parser_montant_fr(row[6]) or ZERO_DECIMAL
        mp_brut = row[7].strip().upper()
        mp = _MAP_MOYEN_PAIEMENT_ODS.get(mp_brut, "Carte bancaire")

        # Retraits DAB vers caisse
        if cpt_5c == compte_caisse and deb > ZERO_DECIMAL:
            montants_dab.append(deb)
            continue

        # Dépenses en espèces
        if mp == "Espèces" and cpt_5c.startswith("6") and deb > ZERO_DECIMAL:
            marchand = comm.split("–")[0].split("-")[0].strip()[:26] or "Commerce local"
            depenses_caisse.append(
                {
                    "compte": cpt_5c,
                    "libelle": comm[:55] or marchand,
                    "partenaire": marchand,
                    "montant": _to_float(deb),
                }
            )
            continue

        # Pensions alimentaires (6511x)
        if cpt_5c.startswith("6511") and deb > ZERO_DECIMAL:
            pensions_par_compte[cpt_5c].append(deb)
            continue

        # Charges courantes variables (classe 6, hors dotations 68, intérêts 66, frais pro 678, déjà en abonnements)
        if (
            cpt_5c.startswith("6")
            and not cpt_5c.startswith(("66", "67", "68"))
            and cpt_5c not in comptes_abonnements
            and deb > ZERO_DECIMAL
            and deb <= Decimal("1500.00")
        ):
            marchand = comm.split("–")[0].split("-")[0].strip()[:26]
            if marchand and len(marchand) >= 2:
                partenaires_counter[marchand] += 1
            stats_comptes[cpt_5c].append(
                {
                    "libelle": comm[:55] if comm else f"Dépense {cpt_5c}",
                    "partenaire": marchand or "Divers",
                    "montant": deb,
                    "mp": mp,
                }
            )

    nb_mois = max(1, len(nb_mois_vus))
    catalogue_variables: list[dict] = []

    # Retenir les 14 comptes variables les plus représentatifs
    comptes_tries = sorted(
        stats_comptes.items(), key=lambda kv: len(kv[1]), reverse=True
    )[:14]
    for cpt_5c, entries in comptes_tries:
        montants = sorted(e["montant"] for e in entries)
        n = len(montants)
        m_min = montants[max(0, n // 4)]
        m_max = montants[min(n - 1, (3 * n) // 4)]
        if m_max < m_min:
            m_max = m_min
        freq_mensuelle = max(1, min(3, round(n / nb_mois)))
        mp_majoritaire = Counter(e["mp"] for e in entries).most_common(1)[0][0]
        # Garder jusqu'à 4 exemples de libellés/partenaires réels
        exemples_uniques: list[tuple[str, str]] = []
        vus: set[str] = set()
        for e in entries:
            cle_p = e["partenaire"].upper()
            if cle_p not in vus:
                vus.add(cle_p)
                exemples_uniques.append((e["libelle"], e["partenaire"]))
            if len(exemples_uniques) >= 4:
                break
        catalogue_variables.append(
            {
                "compte": cpt_5c,
                "freq_mensuelle": freq_mensuelle,
                "montant_min": _to_float(m_min),
                "montant_max": _to_float(m_max),
                "moyen_paiement": mp_majoritaire,
                "exemples": exemples_uniques or [(f"Dépense {cpt_5c}", "Divers")],
            }
        )

    pensions: list[dict] = []
    for cpt_p, vals in sorted(pensions_par_compte.items()):
        med = sorted(vals)[len(vals) // 2]
        pensions.append(
            {
                "compte": cpt_p,
                "montant": _to_float(med),
            }
        )

    retrait_dab = 50.00
    if montants_dab:
        med_dab = sorted(montants_dab)[len(montants_dab) // 2]
        retrait_dab = max(30.0, min(150.0, _to_float(med_dab)))

    return {
        "depenses_variables": catalogue_variables,
        "depenses_caisse": depenses_caisse[:12],
        "retrait_dab": retrait_dab,
        "pensions": pensions,
        "partenaires_frequents": [p for p, _ in partenaires_counter.most_common(20)],
    }


def _construire_bilan_ouverture_perso(
    annee: int,
    comptes_meta: dict[str, dict],
    immobilisations: list[dict],
    soldes_rbe: dict[str, Decimal],
    compte_banque: str,
    compte_caisse: str,
    enveloppes: list[dict],
) -> list[tuple[str, float, float]]:
    """Construit un bilan d'ouverture 100 % équilibré et aligné sur les immos importées."""
    lignes_debit: dict[str, Decimal] = {}
    lignes_credit: dict[str, Decimal] = {}

    # 1. Immobilisations corporelles (21xxx) et amortissements antérieurs (28xxx)
    #    strictement alignés sur les fiches importées du XML pour 0 alerte de cohérence.
    for immo in immobilisations:
        if (immo.get("statut") or "ACTIF").upper() != "ACTIF":
            continue
        cpt_immo = immo["id_compte_immo"]
        val_orig = arrondir_decimal(vers_decimal(immo["valeur_origine"]))
        if cpt_immo in comptes_meta and val_orig > ZERO_DECIMAL:
            lignes_debit[cpt_immo] = arrondir_decimal(
                lignes_debit.get(cpt_immo, ZERO_DECIMAL) + val_orig
            )
        # Amortissement cumulé à fin (annee - 1)
        cpt_amort = immo.get("id_compte_amort", "")
        amort_ant = ZERO_DECIMAL
        for ann in immo.get("annuites", []):
            if int(ann["annee_exercice"]) < annee:
                amort_ant = max(
                    amort_ant, arrondir_decimal(vers_decimal(ann["amort_cumule"]))
                )
        if cpt_amort and cpt_amort in comptes_meta and amort_ant > ZERO_DECIMAL:
            lignes_credit[cpt_amort] = arrondir_decimal(
                lignes_credit.get(cpt_amort, ZERO_DECIMAL) + amort_ant
            )

    # 2. Trésorerie (banque principale + caisse)
    solde_bnq = max(
        Decimal("3500.00"),
        soldes_rbe.get(compte_banque, Decimal("4100.00")),
    )
    solde_caisse = max(
        Decimal("180.00"),
        soldes_rbe.get(compte_caisse, Decimal("200.00")),
    )
    lignes_debit[compte_banque] = arrondir_decimal(solde_bnq)
    if compte_caisse in comptes_meta:
        lignes_debit[compte_caisse] = arrondir_decimal(solde_caisse)

    # 3. Épargne (27xxx) et enveloppes livret (517xx)
    for cpt_s, mnt_s in soldes_rbe.items():
        if cpt_s.startswith(("27", "517")) and cpt_s in comptes_meta and mnt_s > ZERO_DECIMAL:
            lignes_debit[cpt_s] = arrondir_decimal(mnt_s)
    # Garantir des soldes d'ouverture confortables sur les enveloppes actives du XML
    for env in enveloppes:
        cpt_e = env["compte"]
        if cpt_e in comptes_meta:
            lignes_debit[cpt_e] = max(
                lignes_debit.get(cpt_e, ZERO_DECIMAL), Decimal("500.00")
            )
    if "27110" in comptes_meta and "27110" not in lignes_debit:
        lignes_debit["27110"] = Decimal("3500.00")

    # 4. Passif : Emprunts (16xxx), Réserves (10600), RAN (11000), CCA (455xx)
    for cpt_p, mnt_p in soldes_rbe.items():
        if (
            cpt_p.startswith(("16", "455"))
            and cpt_p in comptes_meta
            and mnt_p > ZERO_DECIMAL
        ):
            lignes_credit[cpt_p] = arrondir_decimal(mnt_p)
    if "10600" in comptes_meta and "10600" in soldes_rbe:
        lignes_credit["10600"] = arrondir_decimal(soldes_rbe["10600"])
    if "11000" in comptes_meta and "11000" in soldes_rbe:
        lignes_credit["11000"] = arrondir_decimal(soldes_rbe["11000"])
    # Garantir que l'emprunt principal 16412 existe au passif avec marge suffisante pour 12 mois
    if "16412" in comptes_meta and lignes_credit.get("16412", ZERO_DECIMAL) < Decimal("15000.00"):
        lignes_credit["16412"] = Decimal("120000.00")
    if "16411" in comptes_meta and lignes_credit.get("16411", ZERO_DECIMAL) < Decimal("5000.00"):
        lignes_credit["16411"] = Decimal("24000.00")
    if "16811" in comptes_meta and lignes_credit.get("16811", ZERO_DECIMAL) < Decimal("2000.00"):
        lignes_credit["16811"] = Decimal("3900.00")

    # 5. Équilibrage exact sur 10100 (Patrimoine initial)
    tot_d = sum(lignes_debit.values(), ZERO_DECIMAL)
    tot_c = sum(lignes_credit.values(), ZERO_DECIMAL)
    patrimoine = arrondir_decimal(tot_d - tot_c)
    if patrimoine <= ZERO_DECIMAL:
        # Si le passif dépasse l'actif (rare), gonfler l'épargne 27110 ou banque
        ecart = abs(patrimoine) + Decimal("10000.00")
        cible_act = "27110" if "27110" in comptes_meta else compte_banque
        lignes_debit[cible_act] = arrondir_decimal(
            lignes_debit.get(cible_act, ZERO_DECIMAL) + ecart
        )
        tot_d = sum(lignes_debit.values(), ZERO_DECIMAL)
        patrimoine = arrondir_decimal(tot_d - tot_c)

    cpt_cap = "10100" if "10100" in comptes_meta else next(
        (c for c in sorted(comptes_meta) if c.startswith("10")), "10100"
    )
    lignes_credit[cpt_cap] = arrondir_decimal(
        lignes_credit.get(cpt_cap, ZERO_DECIMAL) + patrimoine
    )

    resultat: list[tuple[str, float, float]] = []
    for cpt in sorted(lignes_debit):
        if lignes_debit[cpt] > ZERO_DECIMAL:
            resultat.append((cpt, _to_float(lignes_debit[cpt]), 0.0))
    for cpt in sorted(lignes_credit):
        if lignes_credit[cpt] > ZERO_DECIMAL:
            resultat.append((cpt, 0.0, _to_float(lignes_credit[cpt])))
    return resultat


def extraire_profil_depuis_sources(
    chemin_ref_xml: str,
    chemin_ods: str = "",
    annee: int = 2027,
) -> tuple[bool, str, dict | None]:
    """Analyse le Pack XML de référentiels (+ ODS optionnel) et retourne un profil calibré."""
    if not chemin_ref_xml or not os.path.isfile(chemin_ref_xml):
        return (
            False,
            f"Fichier XML de référentiels introuvable : {chemin_ref_xml or '(vide)'}",
            None,
        )

    try:
        root = ET.parse(chemin_ref_xml).getroot()
    except Exception as exc:
        return False, f"XML de référentiels illisible : {exc}", None

    if root.tag != "pack_referentiels":
        return (
            False,
            "Le fichier XML sélectionné n'est pas un Pack de référentiels (<pack_referentiels>).",
            None,
        )

    # 1. Plan de comptes & mapping ancien_compte -> nouveau compte 5 chiffres
    comptes_meta: dict[str, dict] = {}
    map_ancien: dict[str, str] = {}
    el_plan = root.find("plan_de_comptes")
    if el_plan is not None:
        for n in el_plan.findall("compte"):
            cid = (n.attrib.get("id") or "").strip()
            est_rac = int(n.attrib.get("est_racine") or "0")
            if not cid or est_rac != 0:
                continue
            comptes_meta[cid] = {
                "libelle": (n.attrib.get("libelle") or cid).strip(),
                "sens": (n.attrib.get("sens") or "D").strip().upper(),
                "classe": int(n.attrib.get("classe") or cid[0]),
                "ancien_compte": (n.attrib.get("ancien_compte") or "").strip(),
            }
            anc = comptes_meta[cid]["ancien_compte"]
            if anc:
                map_ancien[anc] = cid

    comptes_valides = set(comptes_meta.keys())
    if not comptes_valides:
        return False, "Le Pack XML ne contient aucun compte imputable.", None

    # 2. Banques & caisse
    compte_banque = "51210"
    iban_banque = "FR7630004000010001234567830"
    nom_banque = "BNP PARIBAS"
    compte_caisse = "53010"
    el_bnq = root.find("banques")
    if el_bnq is not None:
        for cb in el_bnq.findall("compte_bancaire"):
            t_cpt = (cb.attrib.get("type_compte") or "BANQUE").strip().upper()
            liaisons = [
                (li.attrib.get("id_compte") or "").strip()
                for li in cb.findall("liaison")
                if (li.attrib.get("id_compte") or "").strip()
            ]
            if t_cpt == "CAISSE" and liaisons:
                compte_caisse = liaisons[0]
            elif (cb.attrib.get("est_principal") or "0").strip() == "1" and liaisons:
                compte_banque = liaisons[0]
                iban_banque = (cb.attrib.get("iban") or iban_banque).strip()
                nom_banque = (cb.attrib.get("nom_banque") or nom_banque).strip()

    # 3. Partenaires du répertoire
    partenaires_xml: list[str] = []
    el_tiers = root.find("tiers")
    if el_tiers is not None:
        el_rep = el_tiers.find("repertoire")
        if el_rep is not None:
            for p in el_rep.findall("partenaire"):
                nom_p = (p.attrib.get("nom") or "").strip()
                if nom_p:
                    partenaires_xml.append(nom_p)

    # 4. Abonnements réels
    el_meta = root.find("meta")
    annee_source_xml = annee
    if el_meta is not None:
        el_ex_src = el_meta.find("exercice_source")
        if el_ex_src is not None and (el_ex_src.text or "").strip().isdigit():
            annee_source_xml = int(el_ex_src.text.strip())

    def _calculer_mois_actifs_abo(date_deb_str: str, date_fin_str: str) -> list[int]:
        """Détermine les mois actifs (1..12) d'un abonnement à partir de ses bornes date_debut / date_fin."""
        def _parse_dm(s: str) -> tuple[int, int] | None:
            parts = (s or "").strip().split("/")
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                return int(parts[1]), int(parts[2])
            return None

        d_deb = _parse_dm(date_deb_str)
        d_fin = _parse_dm(date_fin_str)
        # Abonnement ponctuel ou saisonnier sur une seule année (ex: Taxe foncière 01/10/2027 -> 31/10/2027)
        if d_deb and d_fin and d_deb[1] == d_fin[1]:
            m1, m2 = max(1, min(12, d_deb[0])), max(1, min(12, d_fin[0]))
            return list(range(m1, m2 + 1)) if m1 <= m2 else [m1]
        # Abonnement débutant en cours d'exercice source (ex: 01/04/2027 -> "")
        if d_deb and d_deb[1] == annee_source_xml and d_deb[0] > 1:
            return list(range(max(1, min(12, d_deb[0])), 13))
        # Abonnement se terminant en cours d'exercice source
        if d_fin and d_fin[1] == annee_source_xml and d_fin[0] < 12:
            return list(range(1, max(1, min(12, d_fin[0])) + 1))
        return list(range(1, 13))

    abonnements: list[dict] = []
    comptes_abonnements: set[str] = set()
    el_abos = root.find("abonnements")
    if el_abos is not None:
        for ab in el_abos.findall("abonnement"):
            if (ab.attrib.get("actif") or "1").strip() == "0":
                continue
            lib_ab = (ab.attrib.get("libelle") or "").strip()
            if not lib_ab:
                continue
            date_deb_ab = (ab.attrib.get("date_debut") or "").strip()
            date_fin_ab = (ab.attrib.get("date_fin") or "").strip()
            mois_actifs_ab = _calculer_mois_actifs_abo(date_deb_ab, date_fin_ab)
            jour = max(1, min(28, int(ab.attrib.get("jour_prelevement") or "5")))
            montant = _to_float(vers_decimal(ab.attrib.get("montant") or "0"))
            cpt_d = (ab.attrib.get("compte_debit") or "").strip()
            cpt_c = (ab.attrib.get("compte_credit") or compte_banque).strip()
            mp = (ab.attrib.get("moyen_paiement") or "Prélèvement").strip()
            part = (ab.attrib.get("partenaire") or "").strip() or None

            lignes_mod: list[tuple[str, float, float]] = []
            el_lm = ab.find("lignes_modele")
            if el_lm is not None:
                for lg in el_lm.findall("ligne"):
                    c_lg = (lg.attrib.get("compte") or "").strip()
                    d_lg = _to_float(vers_decimal(lg.attrib.get("debit") or "0"))
                    cr_lg = _to_float(vers_decimal(lg.attrib.get("credit") or "0"))
                    if c_lg and (d_lg > 0 or cr_lg > 0):
                        lignes_mod.append((c_lg, d_lg, cr_lg))
            if not lignes_mod and cpt_d and cpt_c and montant > 0:
                lignes_mod = [(cpt_d, montant, 0.0), (cpt_c, 0.0, montant)]

            plan_par_mois: dict[int, list[tuple[str, float, float]]] = {}
            el_pp = ab.find("plan_pluriannuel")
            if el_pp is not None:
                for ech in el_pp.findall("echeance"):
                    d_str = (ech.attrib.get("date") or "").strip()
                    parts_d = d_str.split("/")
                    if len(parts_d) == 3 and parts_d[2].isdigit():
                        an_e = int(parts_d[2])
                        m_e = int(parts_d[1])
                        if an_e == annee or m_e not in plan_par_mois:
                            lgs_e = []
                            for lg in ech.findall("ligne"):
                                c_lg = (lg.attrib.get("compte") or "").strip()
                                d_lg = _to_float(vers_decimal(lg.attrib.get("debit") or "0"))
                                cr_lg = _to_float(vers_decimal(lg.attrib.get("credit") or "0"))
                                if c_lg and (d_lg > 0 or cr_lg > 0):
                                    lgs_e.append((c_lg, d_lg, cr_lg))
                            if lgs_e:
                                plan_par_mois[m_e] = lgs_e

            for c_lg, d_lg, _ in lignes_mod:
                if d_lg > 0 and c_lg.startswith("6"):
                    comptes_abonnements.add(c_lg)

            abonnements.append(
                {
                    "libelle": lib_ab,
                    "date_debut": date_deb_ab,
                    "date_fin": date_fin_ab,
                    "mois_actifs": mois_actifs_ab,
                    "jour": jour,
                    "montant": montant,
                    "compte_debit": cpt_d,
                    "compte_credit": cpt_c,
                    "moyen_paiement": mp,
                    "partenaire": part,
                    "lignes_modele": lignes_mod,
                    "plan_par_mois": plan_par_mois,
                }
            )

    # 5. Budget modèle
    budget_modele: list[dict] = []
    el_bgt = root.find("budget_modele")
    if el_bgt is not None:
        for lb in el_bgt.findall("ligne_budget"):
            cpt_b = (lb.attrib.get("id_compte") or "").strip()
            rub_b = (lb.attrib.get("id_rubrique") or "").strip()
            mnt_b = _to_float(vers_decimal(lb.attrib.get("montant") or "0"))
            if cpt_b and rub_b and mnt_b > 0:
                budget_modele.append(
                    {"id_rubrique": rub_b, "id_compte": cpt_b, "montant": mnt_b}
                )

    # 6. Immobilisations
    immobilisations: list[dict] = []
    el_imm = root.find("immobilisations")
    if el_imm is not None:
        for im in el_imm.findall("immobilisation"):
            annuites = [
                {
                    "annee_exercice": int(an.attrib.get("annee_exercice") or "0"),
                    "amort_cumule": _to_float(vers_decimal(an.attrib.get("amort_cumule") or "0")),
                }
                for an in im.findall("annuite")
            ]
            immobilisations.append(
                {
                    "libelle": (im.attrib.get("libelle") or "").strip(),
                    "id_compte_immo": (im.attrib.get("id_compte_immo") or "").strip(),
                    "id_compte_amort": (im.attrib.get("id_compte_amort") or "").strip(),
                    "valeur_origine": _to_float(vers_decimal(im.attrib.get("valeur_origine") or "0")),
                    "statut": (im.attrib.get("statut") or "ACTIF").strip(),
                    "annuites": annuites,
                }
            )

    # 7. Enveloppes livret
    enveloppes = _extraire_enveloppes_depuis_xml(root)

    # 8. Lecture optionnelle de l'ODS (RBE, MATRICE, JOURNALEXT)
    ods_utilise = False
    soldes_rbe: dict[str, Decimal] = {}
    paies_mensuelles: list[dict] = []
    calibrage_journal: dict = {
        "depenses_variables": [],
        "depenses_caisse": [],
        "retrait_dab": 50.0,
        "pensions": [],
        "partenaires_frequents": [],
    }
    if chemin_ods and os.path.isfile(chemin_ods):
        try:
            feuilles = _lire_lignes_feuille_ods(
                chemin_ods, ("RBE 2025", "MATRICE", "JOURNALEXT")
            )
            if feuilles:
                ods_utilise = True
                soldes_rbe = _extraire_soldes_rbe(
                    feuilles.get("RBE 2025", []), map_ancien, comptes_valides
                )
                paies_mensuelles = _extraire_paies_depuis_matrice(
                    feuilles.get("MATRICE", []),
                    map_ancien,
                    comptes_valides,
                    compte_banque,
                )
                calibrage_journal = _extraire_calibrage_journal_ods(
                    feuilles.get("JOURNALEXT", []),
                    map_ancien,
                    comptes_valides,
                    comptes_abonnements,
                    compte_banque,
                    compte_caisse,
                )
        except Exception:
            # Ne pas bloquer si l'ODS est corrompu/inaccessible : fallback sur le XML seul
            ods_utilise = False

    # Fallback paie si absente de l'ODS (calibrée sur le budget produits 70110 du XML)
    if not paies_mensuelles:
        bgt_sal = sum(
            (
                vers_decimal(b["montant"])
                for b in budget_modele
                if b["id_compte"].startswith("701")
            ),
            ZERO_DECIMAL,
        )
        brut = max(Decimal("3200.00"), bgt_sal or Decimal("3500.00"))
        pas = arrondir_decimal(brut * Decimal("0.07"))
        prev = Decimal("30.00")
        mut = Decimal("25.00")
        net = arrondir_decimal(brut - pas - prev - mut)
        cpt_sal = "70110" if "70110" in comptes_valides else next(
            (c for c in sorted(comptes_valides) if c.startswith("70")), "70110"
        )
        lignes_paie = [(compte_banque, _to_float(net), 0.0)]
        if "61610" in comptes_valides:
            lignes_paie.append(("61610", _to_float(prev), 0.0))
        else:
            net = arrondir_decimal(net + prev)
            lignes_paie[0] = (compte_banque, _to_float(net), 0.0)
        if "61620" in comptes_valides:
            lignes_paie.append(("61620", _to_float(mut), 0.0))
        else:
            net = arrondir_decimal(net + mut)
            lignes_paie[0] = (compte_banque, _to_float(net), 0.0)
        if "63510" in comptes_valides:
            lignes_paie.append(("63510", _to_float(pas), 0.0))
        else:
            net = arrondir_decimal(net + pas)
            lignes_paie[0] = (compte_banque, _to_float(net), 0.0)
        lignes_paie.append((cpt_sal, 0.0, _to_float(brut)))
        paies_mensuelles = [
            {
                "libelle": "Paie mensuelle principale",
                "libelle_banque": "VIR PAIE MENSUELLE",
                "jour": 26,
                "montant_banque": _to_float(net),
                "lignes": lignes_paie,
                "partenaire": "Employeur",
            }
        ]

    # Fallback dépenses variables si absentes de l'ODS (depuis budget_modele)
    if not calibrage_journal["depenses_variables"]:
        for b in budget_modele:
            cpt_b = b["id_compte"]
            if (
                b["id_rubrique"] == "charges_decaissables"
                and cpt_b in comptes_valides
                and cpt_b not in comptes_abonnements
                and not cpt_b.startswith(("66", "67", "68"))
                and b["montant"] >= 15.0
            ):
                lib_c = comptes_meta[cpt_b]["libelle"]
                calibrage_journal["depenses_variables"].append(
                    {
                        "compte": cpt_b,
                        "freq_mensuelle": 1,
                        "montant_min": round(b["montant"] * 0.75, 2),
                        "montant_max": round(b["montant"] * 1.05, 2),
                        "moyen_paiement": "Carte bancaire",
                        "exemples": [(lib_c, lib_c.split()[0][:20])],
                    }
                )
        calibrage_journal["depenses_variables"] = calibrage_journal[
            "depenses_variables"
        ][:12]

    bilan_ouverture = _construire_bilan_ouverture_perso(
        annee=annee,
        comptes_meta=comptes_meta,
        immobilisations=immobilisations,
        soldes_rbe=soldes_rbe,
        compte_banque=compte_banque,
        compte_caisse=compte_caisse,
        enveloppes=enveloppes,
    )

    profil = {
        "chemin_ref_xml": chemin_ref_xml,
        "chemin_ods": chemin_ods if ods_utilise else "",
        "ods_utilise": ods_utilise,
        "compte_banque": compte_banque,
        "iban_banque": iban_banque,
        "nom_banque": nom_banque,
        "compte_caisse": compte_caisse,
        "comptes_meta": comptes_meta,
        "partenaires_xml": partenaires_xml,
        "partenaires_frequents": calibrage_journal["partenaires_frequents"],
        "abonnements": abonnements,
        "budget_modele": budget_modele,
        "immobilisations": immobilisations,
        "enveloppes": enveloppes,
        "soldes_rbe": {k: _to_float(v) for k, v in soldes_rbe.items()},
        "bilan_ouverture": bilan_ouverture,
        "paies_mensuelles": paies_mensuelles,
        "depenses_variables": calibrage_journal["depenses_variables"],
        "depenses_caisse": calibrage_journal["depenses_caisse"],
        "retrait_dab": calibrage_journal["retrait_dab"],
        "pensions": calibrage_journal["pensions"],
    }
    return (
        True,
        f"Profil personnalisé chargé ({len(comptes_valides)} comptes, {len(abonnements)} abonnements"
        + (", calibré sur ODS" if ods_utilise else ", XML seul")
        + ").",
        profil,
    )


def construire_fichier_profil_perso(
    chemin_ref_xml: str,
    chemin_ods: str = "",
    chemin_sortie: str = "",
    annee: int = 2027,
) -> tuple[bool, str, str]:
    """Fusionne le Pack XML de référentiels (+ ODS optionnel) en un fichier JSON unique autonome."""
    ok, msg, profil = extraire_profil_depuis_sources(
        chemin_ref_xml=chemin_ref_xml,
        chemin_ods=chemin_ods,
        annee=annee,
    )
    if not ok or profil is None:
        return False, msg, ""

    try:
        with open(chemin_ref_xml, "r", encoding="utf-8") as f_xml:
            pack_xml_texte = f_xml.read()
    except OSError as exc:
        return False, f"Impossible de lire le Pack XML : {exc}", ""

    if not chemin_sortie:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        chemin_sortie = os.path.join(base_dir, "data", "profil_debug_perso.json")

    dossier_parent = os.path.dirname(os.path.abspath(chemin_sortie))
    if dossier_parent:
        os.makedirs(dossier_parent, exist_ok=True)

    # Ne pas stocker les chemins absolus source dans le fichier portable
    profil_export = dict(profil)
    profil_export.pop("chemin_ref_xml", None)
    profil_export.pop("chemin_ods", None)

    payload = {
        "format": "COMDE_PROFIL_DEBUG_PERSO",
        "version": 1,
        "cree_le": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "pack_referentiels_xml": pack_xml_texte,
        "profil": profil_export,
    }

    tmp_path = f"{chemin_sortie}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f_out:
            json.dump(payload, f_out, ensure_ascii=False, indent=2)
        os.replace(tmp_path, chemin_sortie)
    except OSError as exc:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False, f"Impossible d'écrire le fichier profil : {exc}", ""

    tag_src = "XML + ODS" if profil["ods_utilise"] else "XML seul"
    return (
        True,
        f"Profil unique créé ({tag_src}) : {chemin_sortie}",
        chemin_sortie,
    )


def charger_fichier_profil_perso(
    chemin_json: str,
    annee: int = 2027,
) -> tuple[bool, str, dict | None]:
    """Charge un fichier unique `profil_debug_perso.json` et reconstruit le profil pour `annee`."""
    if not chemin_json or not os.path.isfile(chemin_json):
        return False, f"Fichier profil introuvable : {chemin_json or '(vide)'}", None

    try:
        with open(chemin_json, "r", encoding="utf-8") as f_in:
            payload = json.load(f_in)
    except Exception as exc:
        return False, f"Fichier JSON illisible : {exc}", None

    if not isinstance(payload, dict) or payload.get("format") != "COMDE_PROFIL_DEBUG_PERSO":
        return (
            False,
            "Ce fichier JSON n'est pas un profil Debug personnalisé COMDE valide.",
            None,
        )

    pack_xml_texte = str(payload.get("pack_referentiels_xml") or "").strip()
    profil_brut = payload.get("profil")
    if not pack_xml_texte or not isinstance(profil_brut, dict):
        return False, "Fichier profil incomplet (XML ou calibrage manquant).", None

    # Normaliser les types (tuples et clés mois int pour plan_par_mois)
    profil = dict(profil_brut)
    profil["pack_referentiels_xml"] = pack_xml_texte

    abos_norm = []
    for ab in profil.get("abonnements", []):
        ab_c = dict(ab)
        ab_c["lignes_modele"] = [
            (str(x[0]), float(x[1]), float(x[2])) for x in ab_c.get("lignes_modele", [])
        ]
        plan_int = {}
        for k_m, lgs in (ab_c.get("plan_par_mois") or {}).items():
            try:
                plan_int[int(k_m)] = [
                    (str(x[0]), float(x[1]), float(x[2])) for x in lgs
                ]
            except (TypeError, ValueError):
                continue
        ab_c["plan_par_mois"] = plan_int
        mois_act = ab_c.get("mois_actifs")
        if isinstance(mois_act, list) and mois_act:
            ab_c["mois_actifs"] = [int(x) for x in mois_act]
        else:
            ab_c["mois_actifs"] = list(range(1, 13))
        abos_norm.append(ab_c)
    profil["abonnements"] = abos_norm

    paies_norm = []
    for p in profil.get("paies_mensuelles", []):
        p_c = dict(p)
        p_c["lignes"] = [
            (str(x[0]), float(x[1]), float(x[2])) for x in p_c.get("lignes", [])
        ]
        paies_norm.append(p_c)
    profil["paies_mensuelles"] = paies_norm

    dep_norm = []
    for d in profil.get("depenses_variables", []):
        d_c = dict(d)
        d_c["exemples"] = [
            (str(x[0]), str(x[1])) for x in d_c.get("exemples", []) if len(x) >= 2
        ]
        dep_norm.append(d_c)
    profil["depenses_variables"] = dep_norm

    # Recalculer le bilan d'ouverture exactement aligné sur les amortissements antérieurs de `annee`
    soldes_rbe_dec = {
        str(k): arrondir_decimal(vers_decimal(v))
        for k, v in (profil.get("soldes_rbe") or {}).items()
    }
    profil["bilan_ouverture"] = _construire_bilan_ouverture_perso(
        annee=annee,
        comptes_meta=profil.get("comptes_meta", {}),
        immobilisations=profil.get("immobilisations", []),
        soldes_rbe=soldes_rbe_dec,
        compte_banque=profil.get("compte_banque", "51210"),
        compte_caisse=profil.get("compte_caisse", "53010"),
        enveloppes=profil.get("enveloppes", []),
    )

    tag_src = "XML + ODS" if profil.get("ods_utilise") else "XML seul"
    return (
        True,
        f"Profil unique chargé ({tag_src}, {len(profil.get('comptes_meta', {}))} comptes).",
        profil,
    )
