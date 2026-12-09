import os
import re
import tkinter as tk
import uuid
from datetime import datetime
from tkinter import filedialog, messagebox, ttk


class OFXEditor:
    def __init__(self, root):
        self.root = root
        self.root.title("Éditeur de fichiers OFX - Test Rapprochement")
        self.root.geometry("1000x620")

        self.file_path = ""
        self.raw_content = ""
        self.header_content = ""
        self.footer_content = ""
        self.transactions = []
        self.initial_ledger_bal = 0.0
        self.initial_avail_bal = 0.0
        self.initial_sum = 0.0

        self.setup_ui()

    def setup_ui(self):
        # Barre d'outils supérieure
        toolbar = tk.Frame(self.root, bd=1, relief=tk.RAISED)
        toolbar.pack(side=tk.TOP, fill=tk.X)

        btn_open = tk.Button(
            toolbar, text="📂 Ouvrir OFX", command=self.load_file, padx=10, pady=5
        )
        btn_open.pack(side=tk.LEFT, padx=5, pady=5)

        btn_add = tk.Button(
            toolbar,
            text="➕ Ajouter",
            command=self.add_transaction,
            bg="#e8f5e9",
            fg="#2e7d32",
            padx=10,
            pady=5,
        )
        btn_add.pack(side=tk.LEFT, padx=5, pady=5)

        btn_edit = tk.Button(
            toolbar,
            text="✏️ Modifier",
            command=self.edit_transaction,
            bg="#fff8e1",
            fg="#f57f17",
            padx=10,
            pady=5,
        )
        btn_edit.pack(side=tk.LEFT, padx=5, pady=5)

        btn_delete = tk.Button(
            toolbar,
            text="🗑️ Supprimer",
            command=self.delete_selected,
            bg="#ffebee",
            fg="#c62828",
            padx=10,
            pady=5,
        )
        btn_delete.pack(side=tk.LEFT, padx=5, pady=5)

        btn_save = tk.Button(
            toolbar,
            text="💾 Enregistrer sous...",
            command=self.save_file,
            bg="#e3f2fd",
            fg="#1565c0",
            padx=10,
            pady=5,
        )
        btn_save.pack(side=tk.RIGHT, padx=5, pady=5)

        # Cadre des soldes
        info_frame = tk.Frame(self.root, pady=8, padx=10, bg="#f5f5f5")
        info_frame.pack(side=tk.TOP, fill=tk.X)

        self.lbl_file = tk.Label(
            info_frame,
            text="Aucun fichier chargé",
            bg="#f5f5f5",
            font=("Arial", 9, "italic"),
        )
        self.lbl_file.pack(side=tk.LEFT)

        self.lbl_new_bal = tk.Label(
            info_frame,
            text="Nouveau Solde : 0.00",
            bg="#f5f5f5",
            font=("Arial", 10, "bold"),
            fg="#2e7d32",
        )
        self.lbl_new_bal.pack(side=tk.RIGHT, padx=15)

        self.lbl_orig_bal = tk.Label(
            info_frame, text="Solde Initial : 0.00", bg="#f5f5f5", font=("Arial", 10)
        )
        self.lbl_orig_bal.pack(side=tk.RIGHT, padx=15)

        # Tableau des transactions
        tree_frame = tk.Frame(self.root)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        columns = ("date", "type", "montant", "nom", "memo", "fitid")
        self.tree = ttk.Treeview(
            tree_frame, columns=columns, show="headings", selectmode="extended"
        )

        self.tree.heading("date", text="Date")
        self.tree.heading("type", text="Type")
        self.tree.heading("montant", text="Montant")
        self.tree.heading("nom", text="Libellé (NAME)")
        self.tree.heading("memo", text="Mémo (MEMO)")
        self.tree.heading("fitid", text="ID (FITID)")

        self.tree.column("date", width=100, anchor=tk.CENTER)
        self.tree.column("type", width=80, anchor=tk.CENTER)
        self.tree.column("montant", width=100, anchor=tk.E)
        self.tree.column("nom", width=260)
        self.tree.column("memo", width=260)
        self.tree.column("fitid", width=140)

        scrollbar = ttk.Scrollbar(
            tree_frame, orient=tk.VERTICAL, command=self.tree.yview
        )
        self.tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Raccourcis clavier et double-clic
        self.tree.bind("<Double-1>", lambda event: self.edit_transaction())
        self.tree.bind("<Delete>", lambda event: self.delete_selected())

    def extract_tag(self, text, tag):
        """Extrait la valeur d'une balise OFX (format SGML ou XML)."""
        pattern = re.compile(rf"<{tag}>\s*([^<\r\n]+)", re.IGNORECASE)
        match = pattern.search(text)
        return match.group(1).strip() if match else ""

    def load_file(self):
        path = filedialog.askopenfilename(
            title="Sélectionner un fichier OFX",
            filetypes=[("Fichiers OFX", "*.ofx *.OFX"), ("Tous les fichiers", "*.*")],
        )
        if not path:
            return

        self.file_path = path
        self.lbl_file.config(text=f"Fichier : {os.path.basename(path)}")

        try:
            with open(path, "r", encoding="utf-8") as f:
                self.raw_content = f.read()
        except UnicodeDecodeError:
            with open(path, "r", encoding="latin-1") as f:
                self.raw_content = f.read()

        self.parse_ofx()

    def parse_ofx(self):
        self.transactions = []

        # Extraction des soldes initiaux
        ledger_match = re.search(
            r"<LEDGERBAL>.*?</LEDGERBAL>", self.raw_content, re.DOTALL | re.IGNORECASE
        )
        if ledger_match:
            val = self.extract_tag(ledger_match.group(0), "BALAMT")
            self.initial_ledger_bal = float(val.replace(",", ".")) if val else 0.0
        else:
            self.initial_ledger_bal = 0.0

        avail_match = re.search(
            r"<AVAILBAL>.*?</AVAILBAL>", self.raw_content, re.DOTALL | re.IGNORECASE
        )
        if avail_match:
            val = self.extract_tag(avail_match.group(0), "BALAMT")
            self.initial_avail_bal = (
                float(val.replace(",", ".")) if val else self.initial_ledger_bal
            )
        else:
            self.initial_avail_bal = self.initial_ledger_bal

        # Découpage autour de BANKTRANLIST
        tranlist_match = re.search(
            r"(<BANKTRANLIST>)(.*?)(</BANKTRANLIST>)",
            self.raw_content,
            re.DOTALL | re.IGNORECASE,
        )
        if not tranlist_match:
            messagebox.showerror(
                "Erreur", "Balise <BANKTRANLIST> introuvable dans ce fichier OFX."
            )
            return

        start_idx = tranlist_match.start(2)
        end_idx = tranlist_match.end(2)
        tranlist_body = tranlist_match.group(2)

        stmt_blocks = list(
            re.finditer(
                r"<STMTTRN>.*?</STMTTRN>", tranlist_body, re.DOTALL | re.IGNORECASE
            )
        )

        if stmt_blocks:
            self.header_content = self.raw_content[: start_idx + stmt_blocks[0].start()]
            self.footer_content = self.raw_content[start_idx + stmt_blocks[-1].end() :]
        else:
            self.header_content = self.raw_content[:start_idx] + "\n"
            self.footer_content = self.raw_content[end_idx:]

        for idx, match in enumerate(stmt_blocks):
            block = match.group(0)
            trntype = self.extract_tag(block, "TRNTYPE")
            dtposted = self.extract_tag(block, "DTPOSTED")
            trnamt_str = self.extract_tag(block, "TRNAMT").replace(",", ".")
            trnamt = float(trnamt_str) if trnamt_str else 0.0
            fitid = self.extract_tag(block, "FITID")
            name = self.extract_tag(block, "NAME")
            memo = self.extract_tag(block, "MEMO")

            date_fmt = (
                f"{dtposted[6:8]}/{dtposted[4:6]}/{dtposted[0:4]}"
                if len(dtposted) >= 8
                else dtposted
            )

            self.transactions.append(
                {
                    "id": str(idx),
                    "date_raw": dtposted,
                    "date": date_fmt,
                    "type": trntype,
                    "amount": trnamt,
                    "name": name,
                    "memo": memo,
                    "fitid": fitid,
                    "raw_block": block,
                }
            )

        self.initial_sum = sum(t["amount"] for t in self.transactions)
        self.refresh_table()

    def build_stmt_block(self, t):
        """Reconstruit proprement un bloc <STMTTRN> à partir des données d'une transaction."""
        memo_line = f"<MEMO>{t['memo']}\n" if t.get("memo") else ""
        return (
            f"<STMTTRN>\n"
            f"<TRNTYPE>{t['type']}\n"
            f"<DTPOSTED>{t['date_raw']}\n"
            f"<TRNAMT>{t['amount']:.2f}\n"
            f"<FITID>{t['fitid']}\n"
            f"<NAME>{t['name']}\n"
            f"{memo_line}"
            f"</STMTTRN>"
        )

    def open_transaction_dialog(self, title, initial_data=None):
        """Ouvre une fenêtre modale pour créer ou modifier une transaction."""
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.minsize(560, 340)
        dialog.transient(self.root)
        dialog.grab_set()

        result = {}

        today_str = datetime.now().strftime("%d/%m/%Y")
        default_fitid = f"TEST{datetime.now().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"
        data = initial_data or {
            "date": today_str,
            "type": "DEBIT",
            "amount": -10.00,
            "name": "OPERATION TEST",
            "memo": "",
            "fitid": default_fitid,
        }

        frame = tk.Frame(dialog, padx=20, pady=20)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.columnconfigure(1, weight=1)

        fields = [
            ("Date (JJ/MM/AAAA) :", "date", data["date"]),
            ("Type (DEBIT / CREDIT...) :", "type", data["type"]),
            ("Montant (négatif = débit) :", "amount", f"{data['amount']:.2f}"),
            ("Libellé (NAME) :", "name", data["name"]),
            ("Mémo (MEMO) :", "memo", data["memo"]),
            ("ID Unique (FITID) :", "fitid", data["fitid"]),
        ]

        entries = {}
        for row_idx, (label_text, key, default_val) in enumerate(fields):
            tk.Label(frame, text=label_text, anchor="w").grid(
                row=row_idx, column=0, sticky="w", pady=6
            )
            if key == "type":
                combo = ttk.Combobox(
                    frame,
                    values=[
                        "DEBIT",
                        "CREDIT",
                        "CHECK",
                        "DIRECTDEBIT",
                        "DEP",
                        "ATM",
                        "POS",
                        "XFER",
                    ],
                    width=35,
                )
                combo.set(default_val)
                combo.grid(row=row_idx, column=1, sticky="ew", pady=6, padx=(12, 0))
                entries[key] = combo
            else:
                entry = tk.Entry(frame, width=38)
                entry.insert(0, str(default_val))
                entry.grid(row=row_idx, column=1, sticky="ew", pady=6, padx=(12, 0))
                entries[key] = entry

        def on_validate():
            date_txt = entries["date"].get().strip()
            try:
                dt = datetime.strptime(date_txt, "%d/%m/%Y")
                date_raw = dt.strftime("%Y%m%d000000")
            except ValueError:
                messagebox.showerror(
                    "Format invalide",
                    "La date doit être au format JJ/MM/AAAA (ex: 20/11/2026).",
                    parent=dialog,
                )
                return

            amt_txt = entries["amount"].get().strip().replace(",", ".")
            try:
                amount = float(amt_txt)
            except ValueError:
                messagebox.showerror(
                    "Montant invalide",
                    "Le montant doit être un nombre valide (ex: -45.50 ou 120.00).",
                    parent=dialog,
                )
                return

            trntype = entries["type"].get().strip().upper() or (
                "CREDIT" if amount >= 0 else "DEBIT"
            )
            name = entries["name"].get().strip()
            memo = entries["memo"].get().strip()
            fitid = entries["fitid"].get().strip() or default_fitid

            if not name:
                messagebox.showerror(
                    "Champ requis",
                    "Le libellé (NAME) ne peut pas être vide.",
                    parent=dialog,
                )
                return

            result.update(
                {
                    "date": date_txt,
                    "date_raw": date_raw,
                    "type": trntype,
                    "amount": amount,
                    "name": name,
                    "memo": memo,
                    "fitid": fitid,
                }
            )
            result["raw_block"] = self.build_stmt_block(result)
            dialog.destroy()

        btn_frame = tk.Frame(frame)
        btn_frame.grid(row=len(fields), column=0, columnspan=2, pady=(18, 0))

        tk.Button(
            btn_frame,
            text="Valider",
            command=on_validate,
            bg="#2e7d32",
            fg="white",
            padx=18,
            pady=5,
        ).pack(side=tk.LEFT, padx=10)
        tk.Button(
            btn_frame, text="Annuler", command=dialog.destroy, padx=18, pady=5
        ).pack(side=tk.LEFT, padx=10)

        self.root.wait_window(dialog)
        return result if result else None

    def add_transaction(self):
        if not self.raw_content:
            messagebox.showwarning(
                "Aucun fichier", "Veuillez d'abord ouvrir un fichier OFX."
            )
            return

        new_data = self.open_transaction_dialog("Ajouter une transaction")
        if new_data:
            new_id = str(max([int(t["id"]) for t in self.transactions], default=-1) + 1)
            new_data["id"] = new_id
            self.transactions.append(new_data)
            self.refresh_table()

    def edit_transaction(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo(
                "Information",
                "Sélectionnez une ligne à modifier (ou double-cliquez dessus).",
            )
            return
        if len(selected) > 1:
            messagebox.showwarning(
                "Sélection multiple",
                "Veuillez sélectionner une seule ligne à la fois pour la modifier.",
            )
            return

        target_id = str(selected[0])
        target_tx = next((t for t in self.transactions if t["id"] == target_id), None)
        if not target_tx:
            return

        updated = self.open_transaction_dialog(
            "Modifier la transaction", initial_data=target_tx
        )
        if updated:
            target_tx.update(updated)
            self.refresh_table()

    def refresh_table(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        for t in self.transactions:
            self.tree.insert(
                "",
                tk.END,
                iid=t["id"],
                values=(
                    t["date"],
                    t["type"],
                    f"{t['amount']:.2f}",
                    t["name"],
                    t["memo"],
                    t["fitid"],
                ),
            )

        self.update_balance_display()

    def delete_selected(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo(
                "Information", "Veuillez sélectionner au moins une ligne à supprimer."
            )
            return

        selected_ids = set(str(item) for item in selected)
        self.transactions = [
            t for t in self.transactions if t["id"] not in selected_ids
        ]
        self.refresh_table()

    def get_recalculated_balances(self):
        current_sum = sum(t["amount"] for t in self.transactions)
        diff = current_sum - self.initial_sum
        new_ledger = self.initial_ledger_bal + diff
        new_avail = self.initial_avail_bal + diff
        return new_ledger, new_avail

    def update_balance_display(self):
        new_ledger, _ = self.get_recalculated_balances()
        self.lbl_orig_bal.config(text=f"Solde Initial : {self.initial_ledger_bal:.2f}")
        self.lbl_new_bal.config(text=f"Nouveau Solde : {new_ledger:.2f}")

    def save_file(self):
        if not self.raw_content:
            messagebox.showwarning("Attention", "Aucun fichier n'est ouvert.")
            return

        save_path = filedialog.asksaveasfilename(
            title="Enregistrer le fichier OFX modifié",
            defaultextension=".ofx",
            initialfile=f"modifie_{os.path.basename(self.file_path)}",
            filetypes=[("Fichiers OFX", "*.ofx"), ("Tous les fichiers", "*.*")],
        )
        if not save_path:
            return

        transactions_body = "\n".join(t["raw_block"] for t in self.transactions)
        new_content = self.header_content + transactions_body + self.footer_content

        new_ledger, new_avail = self.get_recalculated_balances()
        new_content = self.update_ofx_metadata(new_content, new_ledger, new_avail)

        try:
            with open(save_path, "w", encoding="utf-8") as f:
                f.write(new_content)
            messagebox.showinfo(
                "Succès",
                f"Fichier enregistré avec succès !\n"
                f"Transactions : {len(self.transactions)}\n"
                f"Nouveau solde : {new_ledger:.2f}",
            )
        except Exception as e:
            messagebox.showerror("Erreur", f"Impossible d'enregistrer le fichier : {e}")

    def update_ofx_metadata(self, content, new_ledger, new_avail):
        """Met à jour les soldes (LEDGERBAL, AVAILBAL) et la plage de dates (DTSTART, DTEND)."""

        def replace_balamt(match, new_val):
            block = match.group(0)
            return re.sub(
                r"(<BALAMT>\s*)([-+]?\d+(?:[.,]\d+)?)",
                lambda m: f"{m.group(1)}{new_val:.2f}",
                block,
                flags=re.IGNORECASE,
            )

        content = re.sub(
            r"<LEDGERBAL>.*?</LEDGERBAL>",
            lambda m: replace_balamt(m, new_ledger),
            content,
            flags=re.DOTALL | re.IGNORECASE,
        )
        content = re.sub(
            r"<AVAILBAL>.*?</AVAILBAL>",
            lambda m: replace_balamt(m, new_avail),
            content,
            flags=re.DOTALL | re.IGNORECASE,
        )

        # Mise à jour cohérente de DTSTART et DTEND
        dates = [
            t["date_raw"] for t in self.transactions if len(t.get("date_raw", "")) >= 8
        ]
        if dates:
            min_date = min(dates)
            max_date = max(dates)
            content = re.sub(
                r"(<DTSTART>\s*)(\d+)",
                lambda m: f"{m.group(1)}{min_date}",
                content,
                flags=re.IGNORECASE,
            )
            content = re.sub(
                r"(<DTEND>\s*)(\d+)",
                lambda m: f"{m.group(1)}{max_date}",
                content,
                flags=re.IGNORECASE,
            )

        return content


if __name__ == "__main__":
    root = tk.Tk()
    app = OFXEditor(root)
    root.mainloop()
