"""Shared Windows caption controls for the standalone Tk windows."""
import tkinter as tk

CAP_W = 36


def caption_buttons(owner, bg, height):
    buttons = []
    for index, (glyph, action) in enumerate((
        ("\ue921", owner.minimize), ("\ue922", owner.toggle_max), ("\ue8bb", owner.close),
    )):
        c = tk.Canvas(owner.title_bar, width=CAP_W, height=height, bg=bg,
                      highlightthickness=0, bd=0)
        c.place(relx=1, x=-owner._snap_border - (3-index)*CAP_W, y=0)
        c.create_text(CAP_W//2, height//2, text=glyph, font=("Segoe MDL2 Assets", -11),
                      fill="#fafafa", tags="symbol")
        hover = "#e81123" if index == 2 else "#525259"
        c.bind("<Enter>", lambda e, color=hover: e.widget.configure(bg=color))
        c.bind("<Leave>", lambda e: e.widget.configure(bg=bg))
        c.bind("<ButtonPress-1>", lambda e: "break")

        def release(event, fn=action):
            if 0 <= event.x < CAP_W and 0 <= event.y < height:
                fn()
            return "break"

        c.bind("<ButtonRelease-1>", release)
        buttons.append(c)
    return buttons
