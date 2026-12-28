import json
import uuid
from fastapi.testclient import TestClient
from app.main import app


def _new_tenant(prefix="Onb"):
    c = TestClient(app)
    uid = uuid.uuid4().hex[:8]
    r = c.post("/auth/signup", json={"email": f"u-{uid}@onb.co", "password": "Password123!", "org": f"{prefix}-{uid}"})
    assert r.status_code == 200, r.text
    return c, {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_messy_multi_app_ai_onboarding_end_to_end():
    c, H = _new_tenant("Velan")

    # 1. Messy Tally CSV (weird headers, Indian currency ₹1,250, closing qty + daily usage -> auto days_of_cover!)
    tally_csv = (
        "Party_Name,Rm_Desc,Lead_Time_Days,Rate_INR,Closing_Qty,Daily_Usage\n"
        "Shree Polymer Exports,Medical Grade PVC,18,\"₹1,250\",240,80\n"
        "Deccan Foil Pvt Ltd,Blister Alu Foil,12,\"₹890\",900,90\n"
    )
    a1 = c.post("/integrations/onboard/analyze", json={"source_name": "Tally Vendor Master", "raw_text": tally_csv, "use_ai": False}, headers=H)
    assert a1.status_code == 200, a1.text
    p1 = a1.json()
    cmap1 = {col["source_column"]: col["target"] for col in p1["columns"]}
    assert cmap1["Party_Name"] == "supplier_id"
    assert cmap1["Rm_Desc"] == "material_id"
    assert cmap1["Rate_INR"] == "unit_cost"
    assert cmap1["Closing_Qty"] == "stock_units"
    assert cmap1["Daily_Usage"] == "daily_burn_rate"

    ap1 = c.post("/integrations/onboard/apply", json={
        "source_name": "Tally Vendor Master",
        "source_system": "tally_erp",
        "column_map": cmap1,
        "raw_text": tally_csv,
    }, headers=H)
    assert ap1.status_code == 200, ap1.text
    assert ap1.json()["graph"]["nodes"] == 4
    assert ap1.json()["graph"]["edges"] == 2
    # Verify derived days_of_cover=3.0 and cleaned currency 1250
    assert ap1.json()["mapped_rows_preview"][0]["unit_cost"] == 1250
    assert ap1.json()["mapped_rows_preview"][0]["days_of_cover"] == 3.0

    # 2. Messy Plant Production CSV linking Material -> Machine -> Production Line -> Finished SKU
    plant_csv = (
        "Line_Code,Equipment_Tag,Input_Material,Finished_SKU,Shift_Supervisor,Util_Pct,Output_Per_Day\n"
        "Cleanroom Line 1,Extruder E4,Medical Grade PVC,IV Infusion Set 20G,Ramesh Kumar,95%,1400\n"
        "Blister Line 2,Thermoform T2,Blister Alu Foil,Sterile Syringe 5ml,Divya S,82%,3200\n"
    )
    a2 = c.post("/integrations/onboard/analyze", json={"source_name": "Plant MES Log", "raw_text": plant_csv, "use_ai": False}, headers=H).json()
    cmap2 = {col["source_column"]: col["target"] for col in a2["columns"]}
    assert cmap2["Line_Code"] == "production_line"
    assert cmap2["Equipment_Tag"] == "machine_id"
    assert cmap2["Finished_SKU"] == "product_id"
    assert cmap2["Shift_Supervisor"] == "employee_name"
    ap2 = c.post("/integrations/onboard/apply", json={
        "source_name": "Plant MES Log",
        "source_system": "plant_mes",
        "column_map": cmap2,
        "raw_text": plant_csv,
    }, headers=H)
    assert ap2.status_code == 200, ap2.text

    # 3. Nested JSON from custom WMS/Dispatch app
    wms_json = json.dumps({"data": [
        {"consignment_no": "DSP-901", "buyer": {"org_name": "Apollo MedCare Ltd"}, "item": {"title": "IV Infusion Set 20G", "qty": 1200}, "origin_hub": "WH-Guindy", "bill_amt_inr": "₹3,60,000", "freight_status": "in_transit"},
        {"consignment_no": "DSP-902", "buyer": {"org_name": "KIMS Health Group"}, "item": {"title": "Sterile Syringe 5ml", "qty": 2500}, "origin_hub": "WH-Guindy", "bill_amt_inr": "₹2,25,000", "freight_status": "delivered"},
    ]})
    a3 = c.post("/integrations/onboard/analyze", json={"source_name": "Custom WMS Dispatch", "raw_text": wms_json, "use_ai": False}, headers=H).json()
    cmap3 = {col["source_column"]: col["target"] for col in a3["columns"]}
    assert cmap3["consignment_no"] == "order_id"
    assert cmap3["buyer.org_name"] == "customer_id"
    assert cmap3["item.title"] == "product_id"
    assert cmap3["origin_hub"] == "warehouse"
    ap3 = c.post("/integrations/onboard/apply", json={
        "source_name": "Custom WMS Dispatch",
        "source_system": "custom_wms",
        "column_map": cmap3,
        "raw_text": wms_json,
    }, headers=H)
    assert ap3.status_code == 200, ap3.text

    # 4. Messy Bank/Razorpay Receivables CSV with fuzzy name mismatch ("Apollo MedCare" vs "Apollo MedCare Ltd")
    bank_csv = (
        "Txn_Ref,Client_Legal_Name,Bill_Amt_INR,Settlement_State,Aging_Days\n"
        "RZP-7781,Apollo MedCare,\"₹3,60,000\",pending,24\n"
        "RZP-7782,KIMS Health Group,\"₹2,25,000\",settled,0\n"
    )
    a4 = c.post("/integrations/onboard/analyze", json={"source_name": "Razorpay Bank Aging", "raw_text": bank_csv, "use_ai": False}, headers=H).json()
    cmap4 = {col["source_column"]: col["target"] for col in a4["columns"]}
    assert cmap4["Txn_Ref"] == "payment_id"
    assert cmap4["Client_Legal_Name"] == "customer_id"
    assert cmap4["Aging_Days"] == "aging_days"
    # Fuzzy entity alias MUST detect "Apollo MedCare" -> "Apollo MedCare Ltd"!
    aliases = a4["alias_merges"]
    assert any(al["incoming"] == "Apollo MedCare" and al["canonical"] == "Apollo MedCare Ltd" for al in aliases), aliases
    alias_map = {al["incoming"]: al["canonical"] for al in aliases if al["approved"]}

    ap4 = c.post("/integrations/onboard/apply", json={
        "source_name": "Razorpay Bank Aging",
        "source_system": "razorpay_bank",
        "column_map": cmap4,
        "alias_map": alias_map,
        "raw_text": bank_csv,
    }, headers=H)
    assert ap4.status_code == 200, ap4.text

    # Verify NO duplicate Apollo MedCare Customer node was created, and systems merged!
    nodes = c.get("/graph/nodes", headers=H).json()
    apollos = [n for n in nodes if "apollo" in n["name"].lower()]
    assert len(apollos) == 1, apollos
    assert set(apollos[0].get("source_systems") or []) >= {"custom_wms", "razorpay_bank"}

    # Verify full A-to-Z causal trace from Tally Supplier -> Plant Line -> WMS Product!
    by_name = {n["name"]: n["id"] for n in nodes}
    tr = c.get(f"/graph/trace?source={by_name['Shree Polymer Exports']}&target={by_name['IV Infusion Set 20G']}", headers=H).json()
    assert tr["found"] is True and tr["hops"] == 3, tr

    # Verify cross-system bridges across all 4 custom apps!
    lin = c.get("/integrations/lineage", headers=H).json()
    assert lin["connected_systems"] == 4
    assert lin["cross_system_bridges"] >= 4
