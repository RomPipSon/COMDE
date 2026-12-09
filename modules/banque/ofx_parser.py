# ==============================================================================
# FICHIER : modules/banque/ofx_parser.py
# RÔLE    : Parseur OFX (SGML v1 / XML v2), normalisation/validation IBAN
#           (Modulo 97) et calcul d'empreinte cryptographique SHA-256.
# ==============================================================================
import hashlib
import html
import os
import re
from datetime import datetime
from typing import Dict, Tuple


def normaliser_iban(iban: str) -> str:
    """Nettoie et met en majuscules un IBAN."""
    if not iban:
        return ""
    return re.sub(r"\s+", "", iban).upper()


def valider_iban(iban: str) -> Tuple[bool, str]:
    """Vérifie le format et la clé modulo 97 d'un IBAN."""
    iban_clean = normaliser_iban(iban)
    if len(iban_clean) < 15 or len(iban_clean) > 34:
        return False, "Longueur IBAN invalide (15 à 34 caractères attendus)."
    if not re.match(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]+$", iban_clean):
        return False, "Format IBAN invalide (code pays + clé + identifiant)."

    rearrange = iban_clean[4:] + iban_clean[:4]
    numerique = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearrange)
    if int(numerique) % 97 != 1:
        return False, "Clé de contrôle IBAN (Modulo 97) invalide."
    return True, iban_clean


def extraire_identifiants_ofx_depuis_iban(iban: str) -> Tuple[str, str]:
    """Déduit le code banque et le numéro de compte OFX depuis un IBAN français."""
    iban_clean = normaliser_iban(iban)
    if iban_clean.startswith("FR") and len(iban_clean) == 27:
        code_banque = iban_clean[4:9]
        numero_compte = iban_clean[14:25]
        return code_banque, numero_compte
    return "", ""


def calculer_hash_transaction_ofx(iban: str, fitid: str) -> str:
    """Calcule l'empreinte SHA-256 unique (IBAN normalisé + FITID bancaire)."""
    base = f"{normaliser_iban(iban)}|{fitid.strip()}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _extraire_balise_ofx(bloc: str, balise: str) -> str:
    """Extrait la valeur d'une balise OFX (avec ou sans balise fermante SGML)."""
    pattern = re.compile(rf"<{balise}>\s*([^<\r\n]+)", re.IGNORECASE)
    match = pattern.search(bloc)
    if not match:
        return ""
    valeur = html.unescape(match.group(1)).strip()
    return valeur.replace("\r", " ").replace("\n", "")


def _convertir_date_ofx(date_ofx: str) -> Tuple[str, int]:
    """Convertit une date OFX (YYYYMMDD...) en ('JJ/MM/AAAA', annee_int)."""
    chiffres = re.sub(r"[^0-9]", "", date_ofx or "")
    if len(chiffres) < 8:
        raise ValueError(f"Date OFX invalide : '{date_ofx}'")
    annee = int(chiffres[0:4])
    mois = int(chiffres[4:6])
    jour = int(chiffres[6:8])
    dt = datetime(annee, mois, jour)
    return dt.strftime("%d/%m/%Y"), annee


def _convertir_montant_ofx(montant_str: str) -> float:
    """Convertit un montant OFX (+125.50, -40,00) en float arrondi à 2 décimales."""
    propre = (montant_str or "").strip().replace(",", ".").replace(" ", "")
    if not propre:
        raise ValueError("Montant OFX vide.")
    return round(float(propre), 2)


def parser_fichier_ofx(chemin_fichier: str) -> Dict:
    """Parse un fichier OFX (SGML v1 ou XML v2) et retourne ses métadonnées et transactions."""
    if not os.path.isfile(chemin_fichier):
        raise FileNotFoundError(f"Fichier OFX introuvable : {chemin_fichier}")

    contenu = None
    for encodage in ("utf-8", "cp1252", "latin-1"):
        try:
            with open(chemin_fichier, "r", encoding=encodage) as f:
                contenu = f.read()
            break
        except UnicodeDecodeError:
            continue

    if contenu is None:
        raise ValueError("Impossible de décoder le fichier OFX (encodage inconnu).")

    if "<OFX>" not in contenu.upper():
        raise ValueError(
            "Le fichier sélectionné ne semble pas être un fichier OFX valide."
        )

    bank_id = _extraire_balise_ofx(contenu, "BANKID")
    branch_id = _extraire_balise_ofx(contenu, "BRANCHID")
    acct_id = _extraire_balise_ofx(contenu, "ACCTID")
    devise = _extraire_balise_ofx(contenu, "CURDEF") or "EUR"

    dt_start_raw = _extraire_balise_ofx(contenu, "DTSTART")
    dt_end_raw = _extraire_balise_ofx(contenu, "DTEND")
    date_debut = _convertir_date_ofx(dt_start_raw)[0] if dt_start_raw else ""
    date_fin = _convertir_date_ofx(dt_end_raw)[0] if dt_end_raw else ""

    solde_final = None
    bloc_ledger = re.search(
        r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|</BANKTRANLIST>|</STMTRS>)",
        contenu,
        re.IGNORECASE | re.DOTALL,
    )
    if bloc_ledger:
        balamt_raw = _extraire_balise_ofx(bloc_ledger.group(1), "BALAMT")
        if balamt_raw:
            solde_final = _convertir_montant_ofx(balamt_raw)

    blocs_trn = re.findall(
        r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))",
        contenu,
        re.IGNORECASE | re.DOTALL,
    )

    transactions = []
    for index, bloc in enumerate(blocs_trn, start=1):
        fitid = _extraire_balise_ofx(bloc, "FITID")
        dtposted_raw = _extraire_balise_ofx(bloc, "DTPOSTED")
        trnamt_raw = _extraire_balise_ofx(bloc, "TRNAMT")
        trntype = _extraire_balise_ofx(bloc, "TRNTYPE") or "OTHER"
        name = _extraire_balise_ofx(bloc, "NAME")
        memo = _extraire_balise_ofx(bloc, "MEMO")
        checknum = _extraire_balise_ofx(bloc, "CHECKNUM")

        if not fitid:
            raise ValueError(f"Transaction #{index} sans balise <FITID> obligatoire.")

        date_op, annee = _convertir_date_ofx(dtposted_raw)
        montant = _convertir_montant_ofx(trnamt_raw)

        parties_libelle = [p for p in (name, memo) if p]
        libelle = " - ".join(parties_libelle) if parties_libelle else trntype
        if checknum and checknum not in libelle:
            libelle = f"{libelle} (Chq {checknum})"

        transactions.append(
            {
                "fitid": fitid,
                "date_operation": date_op,
                "annee": annee,
                "montant": montant,
                "type_op": trntype.upper(),
                "libelle": libelle[:255],
                "memo": memo[:255],
                "checknum": checknum,
            }
        )

    # Repli automatique sur les dates extrêmes des transactions si les balises DTSTART / DTEND manquent
    if not date_debut and transactions:
        try:
            dates = sorted(
                datetime.strptime(t["date_operation"], "%d/%m/%Y")
                for t in transactions
                if t.get("date_operation")
            )
            if dates:
                date_debut = dates[0].strftime("%d/%m/%Y")
        except Exception:
            pass

    if not date_fin and transactions:
        try:
            dates = sorted(
                datetime.strptime(t["date_operation"], "%d/%m/%Y")
                for t in transactions
                if t.get("date_operation")
            )
            if dates:
                date_fin = dates[-1].strftime("%d/%m/%Y")
        except Exception:
            pass

    return {
        "code_banque": bank_id,
        "code_guichet": branch_id,
        "numero_compte": acct_id,
        "devise": devise,
        "date_debut": date_debut,
        "date_fin": date_fin,
        "solde_releve": solde_final,
        "transactions": transactions,
    }
