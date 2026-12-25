"""显示在商品名称下方的候选词。只在点选时写回。"""

import tkinter as tk

from . import config as c


class OfferBar(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=c.COLOR_LIST)
        self.font = app.fonts["small"]
        self.gap = round(6 * app.s)
        self.options = ()
        self.action = None
        self.bind("<Configure>", self._fit)

    def show(self, title, options, action):
        self.action = action
        spec = (title, *options)
        if spec == self.options:
            return
        self.options = spec
        for child in self.winfo_children():
            child.destroy()
        tk.Label(self, text=title, bg=c.COLOR_LIST, fg=c.COLOR_MUTED, font=self.font,
                 bd=0, padx=0, pady=0).pack(side="left")
        for name in options:
            label = tk.Label(self, text=name, font=self.font, cursor="hand2",
                             bg=c.COLOR_CHIP, fg=c.COLOR_ACCENT, bd=0,
                             padx=self.gap, pady=2)
            label.bind("<Enter>", lambda e: e.widget.configure(bg=c.COLOR_CHIP_ACTIVE))
            label.bind("<Leave>", lambda e: e.widget.configure(bg=c.COLOR_CHIP))
            label.bind("<Button-1>", lambda e, value=name: self.action(value))
        self._fit()

    def tint(self, color):
        self.configure(bg=color)
        self.winfo_children()[0].configure(bg=color)

    def _fit(self, event=None):
        heading, *options = self.winfo_children()
        remaining = self.winfo_width() - heading.winfo_reqwidth()
        for i, label in enumerate(options):
            remaining -= self.gap + label.winfo_reqwidth()
            if remaining >= 0 or i == 0:
                if not label.winfo_manager():
                    label.pack(side="left", padx=(self.gap, 0))
            else:
                label.pack_forget()
