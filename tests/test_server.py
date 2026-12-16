from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from sec_edgar_mcp import server


@pytest.fixture(autouse=True)
def reset_ticker_cache() -> None:
    server._ticker_cache = None


def _resp(url: str, *, json_data: Any = None, text: str | None = None, status: int = 200) -> httpx.Response:
    req = httpx.Request("GET", url)
    if json_data is not None:
        return httpx.Response(status, json=json_data, request=req)
    return httpx.Response(status, content=(text or "").encode("utf-8"), request=req)


FORM_4_XML = """<?xml version="1.0"?>
<ownershipDocument>
  <periodOfReport>2026-12-10</periodOfReport>
  <aff10b5One>1</aff10b5One>
  <issuer>
    <issuerCik>0001045810</issuerCik>
    <issuerName>NVIDIA CORP</issuerName>
    <issuerTradingSymbol>NVDA</issuerTradingSymbol>
  </issuer>
  <reportingOwner>
    <reportingOwnerId>
      <rptOwnerCik>0001197649</rptOwnerCik>
      <rptOwnerName>HUANG JEN HSUN</rptOwnerName>
    </reportingOwnerId>
    <reportingOwnerRelationship>
      <isOfficer>1</isOfficer>
      <officerTitle>President and CEO</officerTitle>
    </reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionCode>S</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>10000</value></transactionShares>
        <transactionPricePerShare><value>140.50</value></transactionPricePerShare>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>75000000</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
    <nonDerivativeTransaction>
      <transactionDate><value>2026-12-10</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>500</value></transactionShares>
        <transactionPricePerShare><value>139.00</value></transactionPricePerShare>
      </transactionAmounts>
      <postTransactionAmounts>
        <sharesOwnedFollowingTransaction><value>75000500</value></sharesOwnedFollowingTransaction>
      </postTransactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""


INFOTABLE_XML = """<?xml version="1.0"?>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable>
    <nameOfIssuer>APPLE INC</nameOfIssuer>
    <titleOfClass>COM</titleOfClass>
    <cusip>037833100</cusip>
    <value>50000000</value>
    <shrsOrPrnAmt><sshPrnamt>200000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
  <infoTable>
    <nameOfIssuer>APPLE INC</nameOfIssuer>
    <titleOfClass>COM</titleOfClass>
    <cusip>037833100</cusip>
    <value>30000000</value>
    <shrsOrPrnAmt><sshPrnamt>120000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
  </infoTable>
  <infoTable>
    <nameOfIssuer>COCA COLA CO</nameOfIssuer>
    <titleOfClass>COM</titleOfClass>
    <cusip>191216100</cusip>
    <value>20000000</value>
    <shrsOrPrnAmt><sshPrnamt>300000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>
    <putCall>CALL</putCall>
  </infoTable>
</informationTable>
"""


def _form_d_xml(name: str, industry: str, state: str, sold: str, target: str) -> str:
    return f"""<?xml version="1.0"?>
<edgarSubmission>
  <primaryIssuer>
    <cik>0002011111</cik>
    <entityName>{name}</entityName>
    <issuerAddress><city>San Francisco</city><stateOrCountry>{state}</stateOrCountry></issuerAddress>
    <issuerPhoneNumber>415-555-0100</issuerPhoneNumber>
  </primaryIssuer>
  <relatedPersonsList>
    <relatedPersonInfo>
      <relatedPersonName><firstName>Jane</firstName><lastName>Doe</lastName></relatedPersonName>
    </relatedPersonInfo>
  </relatedPersonsList>
  <offeringData>
    <industryGroup><industryGroupType>{industry}</industryGroupType></industryGroup>
    <federalExemptionsExclusions><item>06b</item></federalExemptionsExclusions>
    <offeringSalesAmounts>
      <totalOfferingAmount>{target}</totalOfferingAmount>
      <totalAmountSold>{sold}</totalAmountSold>
    </offeringSalesAmounts>
  </offeringData>
</edgarSubmission>
"""


def test_form_4_parses_xml_retries_second_cik_and_filters_code(monkeypatch: pytest.MonkeyPatch) -> None:
    efts = {
        "hits": {
            "total": {"value": 1},
            "hits": [
                {
                    "_id": "0001045810-26-000099:form4.xml",
                    "_source": {
                        "adsh": "0001045810-26-000099",
                        "ciks": ["0001197649", "0001045810"],
                        "file_date": "2026-12-11",
                        "xsl": "xslF345X05",
                    },
                }
            ],
        }
    }

    async def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        if "search-index" in url:
            return _resp(url, json_data=efts)
        if "/1197649/" in url:
            r = _resp(url, status=404)
            raise httpx.HTTPStatusError("404", request=r.request, response=r)
        return _resp(url, text=FORM_4_XML)

    monkeypatch.setattr(server, "_http_get", fake_get)

    res = json.loads(asyncio.run(server.search_form_4_insider_trades(query="NVDA", transaction_code="p")))
    assert res["filings_parsed"] == 1
    assert res["returned"] == 1
    row = res["results"][0]
    assert row["ticker"] == "NVDA"
    assert row["insider_name"] == "HUANG JEN HSUN"
    assert row["insider_title"] == "President and CEO"
    assert row["transaction_code"] == "P"
    assert row["shares"] == 500.0
    assert row["price_usd"] == 139.0
    assert row["value_usd"] == 69500.0
    assert row["shares_owned_after"] == 75000500.0
    assert row["is_10b5_1"] is True
    assert "xslF345X05/form4.xml" in row["url"]


def test_form_13f_aggregates_weights_skips_partial_amendment_and_resolves_ticker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    efts = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "ciks": ["0001067983"],
                        "display_names": ["BERKSHIRE HATHAWAY INC (BRK-A)"],
                        "file_date": "2026-11-14",
                    }
                }
            ]
        }
    }
    submissions = {
        "name": "BERKSHIRE HATHAWAY INC",
        "filings": {
            "recent": {
                "form": ["13F-HR/A", "13F-HR"],
                "filingDate": ["2026-11-20", "2026-11-14"],
                "reportDate": ["2026-09-30", "2026-09-30"],
                "accessionNumber": ["0001193125-26-999999", "0001193125-26-463399"],
            }
        },
    }
    amendment_xml = "<edgarSubmission><amendmentType>NEW HOLDINGS</amendmentType></edgarSubmission>"
    index_json = {
        "directory": {
            "item": [
                {"name": "primary_doc.xml", "size": "1200"},
                {"name": "infotable.xml", "size": "48000"},
            ]
        }
    }
    tickers_json = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}

    async def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        if "search-index" in url:
            return _resp(url, json_data=efts)
        if "CIK0001067983.json" in url:
            return _resp(url, json_data=submissions)
        if "000119312526999999/primary_doc.xml" in url:
            return _resp(url, text=amendment_xml)
        if "000119312526463399/index.json" in url:
            return _resp(url, json_data=index_json)
        if "000119312526463399/infotable.xml" in url:
            return _resp(url, text=INFOTABLE_XML)
        if "company_tickers.json" in url:
            return _resp(url, json_data=tickers_json)
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(server, "_http_get", fake_get)

    full = json.loads(asyncio.run(server.search_form_13f_holdings(manager="Berkshire Hathaway")))
    assert full["form"] == "13F-HR"
    assert full["total_portfolio_value_usd"] == 100_000_000
    assert full["total_holdings"] == 2
    assert full["results"][0]["issuer"] == "APPLE INC"
    assert full["results"][0]["shares"] == 320_000
    assert full["results"][0]["portfolio_weight_pct"] == 80.0
    assert full["results"][1]["put_call"] == "CALL"

    filtered = json.loads(asyncio.run(server.search_form_13f_holdings(manager="1067983", ticker_or_issuer="AAPL")))
    assert filtered["returned"] == 1
    assert filtered["results"][0]["cusip"] == "037833100"


def test_form_8k_uses_phrase_query_and_client_side_item_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_params: dict[str, Any] = {}
    efts = {
        "hits": {
            "total": {"value": 3},
            "hits": [
                {
                    "_id": "0001-26-0001:ex99.htm",
                    "_source": {
                        "adsh": "0001-26-0001",
                        "ciks": ["0000123456"],
                        "display_names": ["Alpha Corp (ALPH) (CIK 0000123456)"],
                        "form": "8-K",
                        "file_type": "EX-99.1",
                        "items": ["1.05", "9.01"],
                        "file_date": "2026-12-01",
                    },
                },
                {
                    "_id": "0001-26-0001:main.htm",
                    "_source": {
                        "adsh": "0001-26-0001",
                        "ciks": ["0000123456"],
                        "display_names": ["Alpha Corp (ALPH) (CIK 0000123456)"],
                        "form": "8-K",
                        "file_type": "8-K",
                        "items": ["1.05", "9.01"],
                        "file_date": "2026-12-01",
                    },
                },
                {
                    "_id": "0001-26-0002:other.htm",
                    "_source": {
                        "adsh": "0001-26-0002",
                        "ciks": ["0000999999"],
                        "display_names": ["Beta Inc (BETA)"],
                        "form": "8-K",
                        "file_type": "8-K",
                        "items": ["8.01"],
                        "file_date": "2026-12-05",
                    },
                },
            ],
        }
    }

    async def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        seen_params.update(kwargs.get("params") or {})
        return _resp(url, json_data=efts)

    monkeypatch.setattr(server, "_http_get", fake_get)

    res = json.loads(asyncio.run(server.search_form_8k_events(query="ransomware", item_code="Item 1.05")))
    assert "items" not in seen_params
    assert seen_params["q"] == '"Item 1.05" ransomware'
    assert res["returned"] == 1
    row = res["results"][0]
    assert row["company"] == "Alpha Corp"
    assert row["ticker"] == "ALPH"
    assert row["url"].endswith("/main.htm")


def test_form_d_excludes_pooled_funds_and_filters_state(monkeypatch: pytest.MonkeyPatch) -> None:
    efts = {
        "hits": {
            "total": {"value": 3},
            "hits": [
                {"_source": {"adsh": "0002-26-0001", "ciks": ["0002011111"], "biz_states": ["CA"], "file_date": "2026-12-12"}},
                {"_source": {"adsh": "0002-26-0002", "ciks": ["0002022222"], "biz_states": ["CA"], "file_date": "2026-12-11"}},
                {"_source": {"adsh": "0002-26-0003", "ciks": ["0002033333"], "biz_states": ["NY"], "file_date": "2026-12-10"}},
            ],
        }
    }

    async def fake_get(url: str, **kwargs: Any) -> httpx.Response:
        if "search-index" in url:
            return _resp(url, json_data=efts)
        if "/2011111/" in url:
            return _resp(url, text=_form_d_xml("Example Fund LP", "Pooled Investment Fund", "CA", "5000000", "Indefinite"))
        if "/2022222/" in url:
            return _resp(url, text=_form_d_xml("Acme Robotics Inc", "Other Technology", "CA", "2500000", "4000000"))
        raise AssertionError("NY filing should be pre-filtered via biz_states before XML fetch")

    monkeypatch.setattr(server, "_http_get", fake_get)

    res = json.loads(asyncio.run(server.search_form_d_fundings(state="ca", exclude_pooled_funds=True)))
    assert res["returned"] == 1
    row = res["results"][0]
    assert row["issuer"] == "Acme Robotics Inc"
    assert row["amount_sold_usd"] == 2500000.0
    assert row["target_offering_usd"] == 4000000.0
    assert row["exemptions"] == ["Rule 506(b)"]
    assert row["executives"] == ["Jane Doe"]
    assert row["phone"] == "415-555-0100"


def test_list_tools_and_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == {
        "search_form_4_insider_trades",
        "search_form_13f_holdings",
        "search_form_8k_events",
        "search_form_d_fundings",
    }
    assert all(t.annotations and t.annotations.read_only_hint is True for t in tools)

    assert "error" in json.loads(asyncio.run(server.search_form_4_insider_trades(transaction_code="ZZ")))
    assert "error" in json.loads(asyncio.run(server.search_form_8k_events(item_code="bad")))
    assert "error" in json.loads(asyncio.run(server.search_form_13f_holdings(manager="   ")))

    async def fake_503(url: str, **kwargs: Any) -> httpx.Response:
        r = _resp(url, status=503)
        raise httpx.HTTPStatusError("503", request=r.request, response=r)

    monkeypatch.setattr(server, "_http_get", fake_503)
    err = json.loads(asyncio.run(server.search_form_8k_events()))
    assert "HTTP 503" in err["error"]

    pre_rows, pre_total = server._parse_13f_xml(
        INFOTABLE_XML, manager="Test", filing_date="2022-11-14", report_date="2022-09-30", url="https://sec.gov"
    )
    assert pre_total == 100_000_000_000 and len(pre_rows) == 2

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert server._sec_headers("application/json")["User-Agent"] == server.DEFAULT_SEC_UA
    monkeypatch.setenv("SEC_USER_AGENT", "CustomApp test@example.com")
    assert server._sec_headers("application/json")["User-Agent"] == "CustomApp test@example.com"
