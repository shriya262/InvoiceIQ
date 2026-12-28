"""The look of the app: white cards, decision colours and charts. No business rules.

The main colours are in .streamlit/config.toml.
"""

import math

import altair as alt
import pandas as pd
import streamlit as st

BLUE, TEXT = "#1F5E8C", "#1C2733"
LETTER_WIDTH, CELL_BORDER = 7.5, 18  # pixels, to estimate how many lines a text needs
# decision -> label, chart colour, text colour, Streamlit colour name, icon
DECISIONS = {
    "Approve": ("Approved", "#0AAC23", "#157A2B", "green", ":material/check_circle:"),
    "Manual Review": ("Manual Review", "#FBB315", "#A65300", "orange", ":material/warning:"),
    "Reject/Block": ("Reject/Block", "#DC3C3D", "#B3262B", "red", ":material/block:"),
}

STYLE = """<style>
.stMainBlockContainer { max-width: 1400px; padding: 2.5rem 2rem 3rem; }
.stMain [class*="st-key-card_"] { background: #FFFFFF; }
/* Tables with rows that open an invoice */
[class*="st-key-open_"] * { cursor: pointer !important; }
/* The three decision buttons on the dashboard */
[class*="st-key-decision_"] button { min-height: 3.2rem; border-left-width: 6px; cursor: pointer; }
[class*="st-key-decision_"] button:hover { background: #EAF2F9; color: #1C2733;
    box-shadow: 0 2px 8px rgba(20, 41, 61, .18); }
[class*="st-key-decision_"][class*="_selected"] button { background: #DCEAF6; color: #1C2733;
    border-color: #1F5E8C; }
.stMain [class*="st-key-decision_approve"] button { border-left-color: #0AAC23; }
.stMain [class*="st-key-decision_manual"] button { border-left-color: #FBB315; }
.stMain [class*="st-key-decision_reject"] button { border-left-color: #DC3C3D; }
</style>"""


def apply_style():
    st.html(STYLE)


def show_table(table, key=None, widths=None):
    """A table with coloured decisions. With a key, the user can click a row to open it.

    Returns the position of the clicked row, or None. The columns are never smaller than
    `widths`. A small screen gets a horizontal scroll bar, and long text gets higher rows.
    """
    options = {}
    if key:
        # "single-row" would work only with a click on a small checkbox. Any cell is easier.
        options = {"on_select": "rerun", "selection_mode": "single-cell",
                   "key": f"open_{key}_{st.session_state.get(f'table_{key}', 0)}"}
    event = st.dataframe(
        color_decisions(table) if "Decision" in table else table, hide_index=True,
        row_height=row_height(table, widths or {}),
        height="content" if len(table) <= 10 else "auto",
        column_config={name: st.column_config.Column(width=width)
                       for name, width in (widths or {}).items()}, **options)
    if not key:
        return None
    cells = event.selection.cells  # (row, column) of the clicked cell
    return cells[0][0] if cells and cells[0][0] < len(table) else None


def close_row(key):
    """Forget the clicked row. The browser keeps it, so the table needs a new key."""
    st.session_state[f"table_{key}"] = st.session_state.get(f"table_{key}", 0) + 1


def row_height(table, widths):
    """The height that the longest text needs, or None for normal rows with one line."""
    lines = max((math.ceil(len(str(value)) * LETTER_WIDTH / (width - CELL_BORDER))
                 for name, width in widths.items() if name in table for value in table[name]),
                default=1)
    # Streamlit wraps text only in rows that are higher than 64 pixels.
    return None if lines == 1 else min(max(66, 20 * lines + 16), 116)


def card(name, **options):
    """A white box with a border. `name` must be used only once on a page."""
    return st.container(border=True, key=f"card_{name}", **options)


def number_card(column, label, value, icon, note=""):
    with column, card(f"number_{label}"):
        st.metric(label, value, icon=icon)
        if note:
            st.caption(note)


def decision_badge(decision):
    _, _, _, color, icon = DECISIONS[decision]
    st.badge(decision, icon=icon, color=color)


def color_decisions(table):
    """Show the Decision column of a table in the colour of the decision."""
    def style(value):
        return f"color: {DECISIONS[value][2]}; font-weight: 600" if value in DECISIONS else ""
    return table.style.map(style, subset=["Decision"])


def decision_chart(counts):
    """One bar with three parts."""
    table = pd.DataFrame([
        {"Decision": label, "Invoices": counts[decision], "order": position}
        for position, (decision, (label, *_)) in enumerate(DECISIONS.items())
    ])
    colors = alt.Scale(domain=[label for label, *_ in DECISIONS.values()],
                       range=[color for _, color, *_ in DECISIONS.values()])
    bar = alt.Chart(table).mark_bar(
        size=22, stroke="#FFFFFF", strokeWidth=2, tooltip=None).encode(
        x=alt.X("Invoices:Q", stack="zero", axis=None), order="order:O",
        color=alt.Color("Decision:N", scale=colors, legend=None))
    show_chart(bar, height=42)


def decision_buttons(counts, selected):
    """The three counts as buttons. Returns the decision that was clicked, or None."""
    clicked = None
    for column, (decision, (label, _, _, color, icon)) in zip(st.columns(3), DECISIONS.items()):
        name = decision.split("/")[0].split()[0].lower()  # approve, manual or reject
        state = "_selected" if decision == selected else ""
        action = "list is open" if decision == selected else "show list"
        # The container has the style. The button keeps its key when it is selected.
        with column, st.container(key=f"decision_{name}{state}"):
            if st.button(f":{color}[{icon}] {label}: **{counts[decision]}** · {action}",
                         key=f"show_{name}", width="stretch"):
                clicked = decision
    return clicked


def reasons_chart(reasons):
    table = pd.DataFrame(reasons, columns=["Check", "Invoices"])
    base = alt.Chart(table).encode(
        y=alt.Y("Check:N", sort=None, title=None,
                axis=alt.Axis(labelLimit=230, labelColor=TEXT, labelFontSize=13, labelPadding=8,
                              ticks=False, domain=False)),
        x=alt.X("Invoices:Q", axis=None))
    bars = base.mark_bar(size=16, cornerRadiusEnd=4, color=BLUE, tooltip=None)
    numbers = base.mark_text(align="left", dx=6, color=TEXT, fontSize=13, tooltip=None).encode(
        text="Invoices:Q")
    show_chart(bars + numbers, height=32 * len(table))


def show_chart(chart, height):
    # Every mark needs tooltip=None. Without it, Streamlit adds a tooltip, and the chart library
    # leaves its text ("Invoices 3, Decision ...") at the bottom of every page that is opened next.
    st.altair_chart(chart.properties(height=height, background="transparent")
                    .configure_view(strokeWidth=0))
