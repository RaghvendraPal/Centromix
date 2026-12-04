import streamlit as st

from core import api_client as api
from core import notify
from core import session


def render():
    st.title("Users")
    me = session.user()
    users = api.get("/api/users")
    st.dataframe([{k: u[k] for k in ("email", "display_name", "role", "is_active", "auth_provider", "last_login_at")}
                  for u in users], use_container_width=True, hide_index=True)

    st.subheader("Manage")
    for u in users:
        with st.expander(f"{u['email']} · {u['role']}{'' if u['is_active'] else ' · disabled'}"):
            c = st.columns(3)
            role = c[0].selectbox("Role", ["user", "admin"], index=["user", "admin"].index(u["role"]), key=f"r-{u['id']}")
            active = c[1].toggle("Active", u["is_active"], key=f"a-{u['id']}")
            pw = c[2].text_input("Set new password", type="password", key=f"p-{u['id']}")
            if st.button("Apply", key=f"ap-{u['id']}"):
                body = {}
                if role != u["role"]:
                    body["role"] = role
                if active != u["is_active"]:
                    body["is_active"] = active
                if pw:
                    body["new_password"] = pw
                if body:
                    try:
                        api.patch(f"/api/users/{u['id']}", body)
                        notify.success("User updated", rerun=True)
                    except api.ApiError as e:
                        st.error(e.detail if isinstance(e.detail, str) else "Invalid input")

    st.subheader("Create user")
    with st.form("newuser", clear_on_submit=True):
        c = st.columns(2)
        email, name = c[0].text_input("Email"), c[1].text_input("Name")
        pw, role = c[0].text_input("Initial password", type="password"), c[1].selectbox("Role", ["user", "admin"])
        if st.form_submit_button("Create"):
            try:
                api.post("/api/users", {"email": email, "password": pw, "display_name": name, "role": role})
                notify.success("User created", rerun=True)
            except api.ApiError as e:
                st.error(e.detail if isinstance(e.detail, str) else "Check the email and password")
    st.caption("Tip: turn on **Allow self-registration** in Integrations → General to let people sign up themselves.")
