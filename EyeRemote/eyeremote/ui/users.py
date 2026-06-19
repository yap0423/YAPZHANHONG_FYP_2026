"""
User management screen — list, switch, and delete registered users.
"""

import tkinter as tk
from tkinter import messagebox
from pathlib import Path

from eyeremote import config
from eyeremote.database import (
    get_all_users, delete_user, get_calibration, update_last_used
)
from eyeremote.ui.widgets import TitleBar, AccentButton, GhostButton


class UsersScreen(tk.Frame):
    def __init__(self, master, **kwargs):
        super().__init__(master, bg=config.BG, **kwargs)
        self._selected_id: int | None = None
        self._build_ui()
        self._load_users()

    def _build_ui(self):
        TitleBar(self, title="User Management",
                 back_cmd=lambda: self.master.navigate(
                     "main" if self.master.current_user_id else "entry"
                 )).pack(fill="x")

        tk.Label(self, text="Registered users:", bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL).pack(anchor="w", padx=20, pady=(10, 2))

        list_frame = tk.Frame(self, bg=config.BG2)
        list_frame.pack(fill="both", expand=True, padx=16, pady=4)

        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")

        self._listbox = tk.Listbox(
            list_frame, bg=config.BG2, fg=config.FG,
            selectbackground=config.BTN_BG, selectforeground=config.ACCENT,
            font=config.FONT_BODY, relief="flat",
            yscrollcommand=scrollbar.set, highlightthickness=0,
        )
        self._listbox.pack(fill="both", expand=True)
        scrollbar.config(command=self._listbox.yview)
        self._listbox.bind("<<ListboxSelect>>", self._on_select)

        # Info panel
        self._info_var = tk.StringVar(value="Select a user to see details.")
        tk.Label(self, textvariable=self._info_var, bg=config.BG, fg=config.FG2,
                 font=config.FONT_SMALL, justify="left",
                 wraplength=400).pack(padx=16, pady=6)

        btn_row = tk.Frame(self, bg=config.BG)
        btn_row.pack(pady=10)
        AccentButton(btn_row, text="Switch to User",
                     command=self._switch_user).pack(side="left", padx=6)
        GhostButton(btn_row, text="Delete User",
                    command=self._delete_user).pack(side="left", padx=6)
        GhostButton(btn_row, text="Register New",
                    command=lambda: self.master.navigate("register")).pack(side="left", padx=6)

    def _load_users(self):
        self._listbox.delete(0, tk.END)
        self._users = list(get_all_users())
        for row in self._users:
            self._listbox.insert(tk.END, f"  {row['name']}")

    def _on_select(self, _event=None):
        sel = self._listbox.curselection()
        if not sel:
            return
        user = self._users[sel[0]]
        self._selected_id = user["id"]
        calib = get_calibration(user["id"])
        calib_txt = (
            f"Calibrated: {calib['calibrated_date'][:10]}"
            if calib else "Not calibrated"
        )
        last = user["last_used"] or "Never"
        self._info_var.set(
            f"Name: {user['name']}\n"
            f"Registered: {user['created_date'][:10]}\n"
            f"Last used: {last[:10] if last != 'Never' else last}\n"
            f"{calib_txt}"
        )

    def _switch_user(self):
        if self._selected_id is None:
            messagebox.showwarning("Select user", "Please select a user first.",
                                   parent=self.master)
            return
        update_last_used(self._selected_id)
        self.master.current_user_id = self._selected_id
        self.master.navigate("main")

    def _delete_user(self):
        if self._selected_id is None:
            messagebox.showwarning("Select user", "Please select a user first.",
                                   parent=self.master)
            return
        sel = self._listbox.curselection()
        name = self._users[sel[0]]["name"]
        if not messagebox.askyesno(
            "Confirm delete",
            f"Delete user '{name}' and all their calibration data?\nThis cannot be undone.",
            parent=self.master,
        ):
            return

        # Also delete the model file if it exists
        calib = get_calibration(self._selected_id)
        if calib:
            try:
                Path(calib["model_path"]).unlink(missing_ok=True)
            except Exception:
                pass

        delete_user(self._selected_id)

        if self.master.current_user_id == self._selected_id:
            self.master.current_user_id = None

        self._selected_id = None
        self._info_var.set("User deleted.")
        self._load_users()
