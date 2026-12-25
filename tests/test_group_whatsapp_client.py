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
