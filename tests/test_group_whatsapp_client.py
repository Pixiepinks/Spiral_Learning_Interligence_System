import json
import time
from types import SimpleNamespace
import requests
import pytest
import group_whatsapp_client as g

PHONE="94770000000"

@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("GROUP_WHATSAPP_GATEWAY_ENABLED","true")
    monkeypatch.setenv("GROUP_SLIS_GATEWAY_SECRET","synthetic-key-"*4)
    monkeypatch.setenv("GROUP_SLIS_PILOT_RECIPIENTS",PHONE)


def test_signed_transport_and_no_fallback():
    calls=[]
    def post(url,**kw):
        calls.append((url,kw))
        assert url==g.OUTBOUND_URL
        assert g.verified("outbound",kw["data"],kw["headers"])
        assert not g.verified("inbound",kw["data"],kw["headers"])
        assert json.loads(kw["data"])["recipient"]==PHONE
        assert kw["allow_redirects"] is False
        return SimpleNamespace(status_code=200,json=lambda:{"accepted":True})
    assert g.send(PHONE,"text",post=post,body="SLIS synthetic reply")
    assert len(calls)==1
    assert not g.send("94771111111","text",post=post,body="denied")
    assert len(calls)==1
    def failed(*args,**kw):raise requests.Timeout()
    assert not g.send(PHONE,"text",post=failed,body="not retried")


def test_legacy_pilot_filter_and_minimal_relay(monkeypatch):
    def payload(numbers):
        return {"entry":[{"changes":[{"value":{"metadata":{"phone_number_id":"fake"},"messages":[
            {"from":n,"id":str(i),"type":"text","text":{"body":"hi"}} for i,n in enumerate(numbers)]}}]}]}
    p=payload([PHONE,"94771111111"])
    assert not g.validate_relay(p)
    assert [m["from"] for m in g.filter_legacy_payload(p)["entry"][0]["changes"][0]["value"]["messages"]]==["94771111111"]
    assert g.validate_relay(payload([PHONE]))
    assert not g.validate_relay(payload(["94771111111"]))
    raw=json.dumps(payload([PHONE])).encode()
    assert g.verified("inbound",raw,g.signed_headers("inbound",raw))
    assert not g.verified("inbound",raw,g.signed_headers("inbound",raw,int(time.time())-301))
    monkeypatch.setenv("GROUP_WHATSAPP_GATEWAY_ENABLED","false")
    assert g.filter_legacy_payload(p)==p and not g.uses_gateway(PHONE)


def test_live_mode_accepts_support_but_not_nonpilot_template(monkeypatch):
    other = "94771111111"
    monkeypatch.setenv("GROUP_SLIS_LIVE_ENABLED", "true")
    calls = []
    def post(url, **kw):
        calls.append(json.loads(kw["data"]))
        return SimpleNamespace(status_code=200,json=lambda:{"accepted":True})
    assert g.uses_gateway(other)
    assert g.send(other, "text", post=post, body="support")
    assert not g.send(other, "template", post=post, name="slis_account_created_v2")
    assert len(calls)==1
    payload={"entry":[{"changes":[{"value":{"metadata":{"phone_number_id":"fake"},"messages":[
        {"from":other,"id":"m1","type":"text","text":{"body":"SLIS"}}]}}]}]}
    assert g.validate_relay(payload)
    assert g.filter_legacy_payload(payload)["entry"] == []
    monkeypatch.setenv("GROUP_SLIS_PILOT_RECIPIENTS","")
    assert g.configured()
    monkeypatch.setenv("GROUP_SLIS_LIVE_ENABLED","false")
    assert not g.configured() and not g.uses_gateway(other)


def test_private_student_directory_requires_actual_private_admin(monkeypatch):
    import ast
    from pathlib import Path
    from flask import Flask, jsonify, session
    from unittest.mock import Mock
    from home_visits import mark_admin_login

    monkeypatch.setenv("ADMIN_EMAIL","admin@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD","test-private-admin-password")
    app=Flask(__name__)
    app.config["SECRET_KEY"]="test-private-session-key-longer-than-thirty-two"
    fake_student=SimpleNamespace(id=1, name="Fictional", grade="AL", medium="English",
                                email="student@example.test", parent_email="parent@example.test",
                                mobile="94771111111")
    query=Mock()
    query.order_by.return_value.all.return_value=[fake_student]
    ns={"app":app,"group_whatsapp":g,"jsonify":jsonify,
        "Student":SimpleNamespace(query=query,id=Mock()),
        "student_whatsapp_number":lambda student:student.mobile}
    tree=ast.parse((Path(__file__).resolve().parents[1]/"app.py").read_text(encoding="utf-8"))
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="get_students")
    exec(compile(ast.Module(body=[node],type_ignores=[]),"app.py","exec"),ns)
    @app.post("/test-auth")
    def auth():
        session["admin_logged_in"]=True
        mark_admin_login()
        return "",200
    client=app.test_client()
    assert client.get("/students").status_code==403
    with client.session_transaction() as sess:
        sess["school_admin_logged_in"]=True
    assert client.get("/students").status_code==403
    with client.session_transaction() as sess:
        sess["admin_logged_in"]=True
    assert client.get("/students").status_code==403
    query.order_by.assert_not_called()
    assert client.post("/test-auth").status_code==200
    response=client.get("/students")
    assert response.status_code==200
    assert response.json["students"][0]["name"]=="Fictional"
    assert "no-store" in response.headers["Cache-Control"]


def test_private_inbox_csrf_protects_replies(monkeypatch):
    from flask import Flask, session
    from home_visits import mark_admin_login
    monkeypatch.setenv("ADMIN_EMAIL","admin@example.test")
    monkeypatch.setenv("ADMIN_PASSWORD","test-private-admin-password")
    app=Flask(__name__)
    app.config["SECRET_KEY"]="test-private-session-key-longer-than-thirty-two"
    @app.get("/token")
    def token():
        session["admin_logged_in"]=True
        mark_admin_login()
        return g.inbox_csrf_token()
    @app.post("/reply")
    def reply():
        return ("accepted",200) if g.inbox_post_allowed() else ("denied",403)
    c=app.test_client()
    assert c.post("/reply").status_code==403
    token=c.get("/token").text
    assert c.post("/reply").status_code==403
    assert c.post("/reply",data={"group_whatsapp_csrf":"wrong"}).status_code==403
    assert c.post("/reply",data={"group_whatsapp_csrf":token}).status_code==200
    with c.session_transaction() as sess:
        sess.pop("home_visit_admin")
    assert c.post("/reply",data={"group_whatsapp_csrf":token}).status_code==403
