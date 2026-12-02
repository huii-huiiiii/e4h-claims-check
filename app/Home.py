"""Entry point: `streamlit run app/Home.py`.

Pages are grouped by who would use them in a real product: agency billers see the
claims check; the rulebook and validation are Exchange4Health's own tools.
"""

import streamlit as st

st.set_page_config(page_title="Claims check", page_icon=":material/fact_check:", layout="wide")

pages = {
    "For agency billers": [
        st.Page("pages/claims_check.py", title="Claims check", icon=":material/fact_check:", default=True),
    ],
    "For Exchange4Health": [
        st.Page("pages/rulebook.py", title="Rulebook", icon=":material/menu_book:"),
        st.Page("pages/validation.py", title="Validation", icon=":material/verified:"),
    ],
}

st.navigation(pages).run()
