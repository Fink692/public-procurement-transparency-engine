import os
os.environ["DATABASE_URL"] = "sqlite:///./test.db"
os.environ["INGEST_SYNCHRONOUS"] = "true"
os.environ["API_KEY"] = "test-key"

from fastapi.testclient import TestClient
from app.database import Base, engine
from app.main import app, retrieve_official_csv
from app.ingestion import federal_contract_releases


def setup_function():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def release(ocid, supplier, title="Road resurfacing", value=100, bid_count=1, amendment=False):
    contracts = [{"id": f"c-{ocid}", "awardID": f"a-{ocid}", "title": title, "value": {"amount": value}, "amendments": [{"date": "2025-01-01"}] if amendment else []}]
    details = [{"tenderers": [{"id": supplier}], "value": {"amount": value}}]
    if bid_count > 1: details.append({"tenderers": [{"id": "competitor"}], "value": {"amount": value + 1}})
    return {"ocid": ocid, "id": f"r-{ocid}", "buyer": {"id": "buyer", "name": "City"},
            "tender": {"title": title, "value": {"amount": 80}, "tenderPeriod": {"startDate": "2024-01-01T00:00:00Z"}},
            "parties": [{"id": supplier, "name": supplier}, {"id": "competitor", "name": "Competitor"}],
            "bids": {"details": details}, "awards": [{"id": f"a-{ocid}", "suppliers": [{"id": supplier}]}], "contracts": contracts}


def test_ingestion_is_idempotent_and_flags_repeated_single_bid_awards():
    with TestClient(app) as client:
        headers = {"X-API-Key": "test-key"}
        publisher = client.post("/publishers", json={"name": "City", "jurisdiction": "city"}, headers=headers).json()
        payload = {"releases": [release(f"ocds-{i}", "winner") for i in range(3)]}
        response = client.post("/ingestions/upload", json={"publisher_id": publisher["id"], "payload": payload}, headers=headers)
        assert response.status_code == 200
        again = client.post("/ingestions/upload", json={"publisher_id": publisher["id"], "payload": payload}, headers=headers).json()
        assert again["deduplicated"] is True
        result = client.get("/findings", headers=headers).json()["items"]
        assert any(x["rule_id"] == "single_bid_repeat" for x in result)
        assert all("corrupt" not in str(x["evidence"]).lower() for x in result)


def test_api_key_is_required():
    with TestClient(app) as client:
        assert client.get("/publishers").status_code == 422


def test_dashboard_is_not_cached_and_contains_evidence_dialog():
    with TestClient(app) as client:
        response = client.get("/dashboard/")
        assert response.status_code == 200
        assert response.headers["cache-control"].startswith("no-store")
        assert 'id="evidenceOverlay"' in response.text
        assert 'data-finding-id' in response.text


def test_demo_bootstrap_loads_a_review_lead():
    with TestClient(app) as client:
        headers = {"X-API-Key": "test-key"}
        assert client.post("/demo/bootstrap", headers=headers).status_code == 200
        findings = client.get("/findings", headers=headers).json()["items"]
        assert any(item["rule_id"] == "single_bid_repeat" for item in findings)
        overview = client.get("/summaries/spending-by-publisher", headers=headers)
        assert overview.status_code == 200
        assert len(overview.json()) == 3
        evidence = client.get(f"/findings/{findings[0]['id']}/evidence", headers=headers).json()
        assert evidence["publisher"]["name"]
        assert "does not establish" in evidence["review_note"]


def test_federal_contract_csv_maps_to_a_provenanced_ocds_subset():
    csv_text = "reference_number,vendor_name,buyer_name,contract_date,description_en,contract_value,commodity_type\nC-1,Example Supplier,Example Department,2025-01-02,Data services,12345.67,S\n"
    release = federal_contract_releases(csv_text)[0]
    assert release["ocid"] == "canada-federal-C-1"
    assert release["buyer"]["name"] == "Example Department"
    assert release["contracts"][0]["value"]["amount"] == 12345.67


def test_official_csv_redirect_page_is_resolved(monkeypatch):
    class Response:
        def __init__(self, text): self.text = text
        def raise_for_status(self): pass
    calls = []
    def fake_get(url, **kwargs):
        calls.append(url)
        return Response('<title>Redirecting...</title><a href="https://official.example/contracts.csv?sig=abc&amp;x=1">CSV</a>') if len(calls) == 1 else Response('reference_number,vendor_name,buyer_name\nC-1,V,B')
    monkeypatch.setattr("app.main.httpx.get", fake_get)
    assert retrieve_official_csv("https://portal.example/contracts") == "reference_number,vendor_name,buyer_name\nC-1,V,B"
    assert calls[1] == "https://official.example/contracts.csv?sig=abc&x=1"
