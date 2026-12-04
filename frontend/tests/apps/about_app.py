"""Test harness page: the real How it works page."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from views import about

about.render()
