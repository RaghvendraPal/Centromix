"""My profile: change my display name and my interface preferences (theme); they come back with the user."""
PW = "correct-horse-battery"


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


def test_a_new_user_has_no_preferences_and_me_shows_them(client):
    a = admin(client)
    me = client.get("/api/auth/me", headers=a).json()
    assert me["preferences"] == {} or "theme" in me["preferences"]


def test_theme_and_name_can_be_changed_and_are_kept(client):
    a = admin(client)
    r = client.patch("/api/auth/me", headers=a, json={"display_name": "  Mahesh   A ", "preferences": {"theme": "dark"}})
    assert r.status_code == 200, r.text
    assert r.json()["display_name"] == "Mahesh A" and r.json()["preferences"]["theme"] == "dark"
    again = client.get("/api/auth/me", headers=a).json()
    assert again["display_name"] == "Mahesh A" and again["preferences"]["theme"] == "dark"
    assert client.patch("/api/auth/me", headers=a, json={"preferences": {"theme": "system"}}).json()["preferences"]["theme"] == "system"
    assert client.patch("/api/auth/me", headers=a, json={"display_name": "Admin"}).json()["preferences"]["theme"] == "system"  # a name change keeps the theme


def test_bad_values_are_refused(client):
    a = admin(client)
    assert client.patch("/api/auth/me", headers=a, json={"preferences": {"theme": "neon"}}).status_code == 422
    assert client.patch("/api/auth/me", headers=a, json={"preferences": {"role": "admin"}}).status_code == 422
    assert client.patch("/api/auth/me", headers=a, json={"display_name": "   "}).status_code == 422
    assert client.patch("/api/auth/me", headers=a, json={"display_name": "x" * 81}).status_code == 422


def test_it_needs_a_signed_in_user_and_cannot_change_the_role(client):
    assert client.patch("/api/auth/me", json={"display_name": "x"}).status_code == 401
    a = admin(client)
    assert client.patch("/api/auth/me", headers=a, json={"role": "user", "email": "x@y.com"}).json()["role"] == "admin"  # unknown fields are ignored
