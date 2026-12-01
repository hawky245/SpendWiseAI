import streamlit as st


def apply_theme():
    st.markdown(
        """
        <style>
        .stApp {
            background-color: #0B1220;
            color: #FFFFFF;
        }

        section[data-testid="stSidebar"] {
            background-color: #111827;
        }
        section[data-testid="stSidebar"] * {
            color: #FFFFFF;
        }

        h1, h2, h3, h4, h5, h6 {
            color: #FFFFFF;
        }

        p, div, span, label {
            color: #FFFFFF;
        }

        .secondary-text, .stCaption {
            color: #94A3B8 !important;
        }

        .stButton > button {
            background-color: #14B8A6;
            color: #0B1220;
            border: none;
            font-weight: 600;
        }
        .stButton > button:hover {
            background-color: #0D9488;
            color: #FFFFFF;
        }

        hr {
            border-color: #14B8A6;
        }

        div[data-baseweb="select"] > div {
            background-color: #111827;
            color: #FFFFFF;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
