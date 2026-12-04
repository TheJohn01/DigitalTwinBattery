"""Sources tab: every published source the program uses."""
import streamlit as st

from battery_twin.sources import SOURCES


def render(*, sources_tab, **_):
    """Sources tab."""
    with sources_tab:
        st.write("Every published source the program uses, and what it is used for. Values read "
                 "from papers are in `src/battery_twin/data/`; the fits are in "
                 "`scripts/fit_ageing.py`.")
        for area in dict.fromkeys(src["Area"] for src in SOURCES):
            st.markdown(f"#### {area}")
            for src in (x for x in SOURCES if x["Area"] == area):
                link = f" [{src['Link']}]({src['Link']})" if src["Link"] else ""
                st.markdown(f"- {src['Reference']}{link}  \n  *Used for:* {src['Used for']}")
