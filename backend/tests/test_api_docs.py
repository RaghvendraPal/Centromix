"""The OpenAPI/Swagger reference must stay valid and complete as routes are added."""
import pytest
from openapi_spec_validator import validate

PUBLIC = {"/api/auth/config", "/api/auth/register", "/api/auth/login", "/api/auth/refresh", "/api/auth/extend",
          "/api/auth/logout", "/api/oauth/callback", "/api/oauth/{plugin_id}/launch", "/healthz"}


@pytest.fixture(scope="module")
def spec():
    from app.main import app
    return app.openapi()


def operations(spec):
    for path, item in spec["paths"].items():
        for method, op in item.items():
            yield method.upper(), path, op


def test_spec_is_valid_openapi_3(spec):
    validate(spec)
    assert spec["openapi"].startswith("3.")
    assert spec["info"]["title"] and len(spec["info"]["description"]) > 200
    assert {t["name"] for t in spec["tags"]} >= {"auth", "users", "plugins", "settings", "credential-store", "chat", "webex"}


def test_every_operation_is_documented(spec):
    ops = list(operations(spec))
    assert len(ops) >= 35
    for method, path, op in ops:
        where = f"{method} {path}"
        assert op.get("tags"), f"{where}: no tag"
        assert op.get("summary") and "_" not in op["summary"], f"{where}: missing or auto-generated summary"
        assert len(op.get("description", "")) >= 25, f"{where}: description too short"
        assert any(code in op["responses"] for code in ("200", "201", "204", "302", "307")), \
            f"{where}: no success response documented"


def test_success_responses_have_schemas(spec):
    for method, path, op in operations(spec):
        for code in ("200", "201"):
            if code in op["responses"]:
                schema = op["responses"][code].get("content", {}).get("application/json", {}).get("schema")
                assert schema and schema != {}, f"{method} {path} {code}: untyped response"


def test_security_matches_access_rules(spec):
    scheme = spec["components"]["securitySchemes"]["HTTPBearer"]
    assert scheme["scheme"] == "bearer" and scheme["bearerFormat"] == "JWT" and scheme["description"]
    for method, path, op in operations(spec):
        where = f"{method} {path}"
        if path in PUBLIC:
            assert "security" not in op, f"{where} is public but marked secured"
        else:
            assert op.get("security"), f"{where}: protected route without a security requirement"
            assert "401" in op["responses"], f"{where}: 401 not documented"
            if "(admin)" in op["description"].lower() or op["description"].startswith("**Admin"):
                assert "403" in op["responses"], f"{where}: admin route without 403"


def test_write_confirmation_is_documented(spec):
    call = spec["paths"]["/api/plugins/{plugin_id}/tools/{tool}/call"]["post"]
    assert "409" in call["responses"] and "confirm" in call["description"]
    send = spec["paths"]["/api/webex/spaces/{space_id}/messages"]["post"]
    assert "409" in send["responses"] and "confirm" in send["description"]


def test_request_examples_exist_for_key_payloads(spec):
    schemas = spec["components"]["schemas"]
    for name in ("RegisterIn", "LoginIn", "PluginIn", "ToolCall", "StoreIn", "SettingsIn", "ChatIn"):
        assert schemas[name].get("examples"), f"{name}: no example payload"


def _response_schema_names(spec):
    """Names of every schema reachable from a success response (request-only models are excluded)."""
    schemas, seen, stack = spec["components"]["schemas"], set(), []

    def refs(node):
        if isinstance(node, dict):
            if "$ref" in node:
                yield node["$ref"].rsplit("/", 1)[-1]
            for v in node.values():
                yield from refs(v)
        elif isinstance(node, list):
            for v in node:
                yield from refs(v)

    for _, _, op in operations(spec):
        for code, resp in op["responses"].items():
            if code.startswith("2"):
                stack += list(refs(resp))
    while stack:
        name = stack.pop()
        if name not in seen:
            seen.add(name)
            stack += list(refs(schemas[name]))
    return seen


def test_no_secret_fields_in_responses(spec):
    """Nothing the API returns may carry credential values (request models may accept them)."""
    value_names = {"password", "password_hash", "client_secret", "secret_ciphertext", "api_key", "vault_token",
                   "access_secret"}
    # metadata that *describes* secrets without carrying them: a flag, or a list of names
    flag, names = {"secret"}, {"secrets", "secrets_set", "secret_names"}
    reachable = _response_schema_names(spec)
    assert {"TokenPair", "PluginOut", "SettingOut", "StoreStateOut"} <= reachable  # the traversal really works
    for name in reachable:
        for prop, schema in spec["components"]["schemas"][name].get("properties", {}).items():
            where = f"{name}.{prop}"
            assert prop not in value_names, f"response model field {where} could carry a credential value"
            if prop in flag:
                assert schema.get("type") == "boolean", f"{where} must be a boolean flag"
            if prop in names:
                assert schema.get("type") == "array" and schema["items"].get("type") == "string", \
                    f"{where} must be a list of names"


def test_swagger_ui_and_spec_are_served(client):
    r = client.get("/docs")
    assert r.status_code == 200 and "SwaggerUIBundle" in r.text and "/openapi.json" in r.text
    assert client.get("/openapi.json").json()["info"]["title"] == "Centromix API"
