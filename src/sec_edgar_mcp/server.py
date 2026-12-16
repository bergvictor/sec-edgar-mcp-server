from __future__ import annotations

import asyncio
from datetime import date, timedelta
import functools
import json
import os
import re
import time
from typing import Any
import xml.etree.ElementTree as ET

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from sec_edgar_mcp import __version__

SEC_EFTS_URL = "https://efts.sec.gov/LATEST/search-index"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
SEC_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik_num}/{adsh_nodash}/{filename}"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"

DEFAULT_SEC_UA = "sec-edgar-mcp-server victor.berg@vimplement.com"
SEC_REQUEST_INTERVAL = 0.16  # <= 6.25 req/s, under SEC's 10 req/s fair-access cap
SEC_EXACT_USD_CUTOFF = "2023-01-03"  # Release 34-95148 switched 13F <value> from thousands to USD
TICKERS_TTL_SECONDS = 86400
EFTS_PAGE_SIZE = 100
MAX_LIMIT = 50
MAX_DAYS_BACK = 3650

TX_CODE_LABELS: dict[str, str] = {
    "P": "Open-Market Purchase",
    "S": "Open-Market Sale",
    "M": "Option Exercise / Conversion",
    "A": "Grant / Award",
    "F": "Tax Withholding",
    "G": "Gift",
    "D": "Disposition to Issuer",
    "C": "Conversion of Derivative",
    "X": "Option Exercise",
    "J": "Other Acquisition / Disposition",
    "K": "Equity Swap",
    "I": "Discretionary Transaction",
    "V": "Voluntarily Reported",
    "W": "Will / Laws of Descent",
    "L": "Small Acquisition",
    "Z": "Voting Trust Deposit / Withdrawal",
}

ITEM_LABELS: dict[str, str] = {
    "1.01": "Entry into Material Definitive Agreement",
    "1.02": "Termination of Material Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.04": "Mine Safety Reporting",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of Direct Financial Obligation",
    "2.04": "Triggering Events Accelerating Financial Obligation",
    "2.05": "Exit or Disposal Activities",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Registrant Certifying Accountant",
    "4.02": "Non-Reliance on Previously Issued Financial Statements",
    "5.01": "Changes in Control of Registrant",
    "5.02": "Departure/Election of Directors or Principal Officers",
    "5.03": "Amendments to Articles/Bylaws",
    "5.04": "Temporary Suspension of Employee Benefit Plan Trading",
    "5.05": "Amendments to Code of Ethics",
    "5.06": "Change in Shell Company Status",
    "5.07": "Submission of Matters to Vote",
    "5.08": "Shareholder Director Nominations",
    "6.01": "ABS Informational and Computational Material",
    "6.02": "Change of Servicer or Trustee",
    "6.03": "Change in Credit Enhancement or External Support",
    "6.04": "Failure to Make a Required Distribution",
    "6.05": "Securities Act Updating Disclosure",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}

EXEMPTION_MAP: dict[str, str] = {
    "06b": "Rule 506(b)",
    "06c": "Rule 506(c)",
    "04": "Rule 504",
    "05": "Rule 505",
    "3C": "Section 3(c)",
    "3C.1": "Section 3(c)(1)",
    "3C.7": "Section 3(c)(7)",
}

_EMPTY_TICKERS = frozenset({"", "NONE", "N/A", "NA", "NOT APPLICABLE"})
_ORG_SUFFIXES = frozenset({
    "inc", "llc", "lp", "llp", "ltd", "corp", "corporation", "co", "company",
    "management", "capital", "asset", "associates", "partners", "advisors",
    "advisers", "investments", "investment", "investors", "group", "fund",
    "holdings", "trust", "family", "office", "global", "the", "and", "plc",
})

_RE_CIK = re.compile(r"^(?:cik)?\s*0*(\d{1,10})$", re.IGNORECASE)
_RE_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_RE_ITEM_PREFIX = re.compile(r"^item\s+", re.IGNORECASE)
_RE_ITEM_CODE = re.compile(r"^\d+\.\d{2}$")
_RE_TRAILING_CIK = re.compile(r"\s*\(CIK\s+\d+\)\s*$", re.IGNORECASE)
_RE_TRAILING_PARENS = re.compile(r"\s+\(([^()]+)\)\s*$")
_RE_TICKER_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,9}$")
_RE_10B51 = re.compile(r"10b5-1", re.IGNORECASE)
_RE_10B51_NEG = re.compile(r"\b(?:not|no|never|without)\b[^.;]{0,45}10b5-1", re.IGNORECASE)

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

mcp = MCPServer("sec-edgar-mcp-server", version=__version__)

_last_req_at = 0.0
_pacer_lock: asyncio.Lock | None = None
_pacer_loop: asyncio.AbstractEventLoop | None = None
_ticker_cache: tuple[float, dict[str, str]] | None = None


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _norm(raw: str) -> str:
    return _RE_NON_ALNUM.sub(" ", raw.lower()).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _txt(node: ET.Element | None, path: str) -> str | None:
    if node is None:
        return None
    el = node.find(path)
    if el is None or el.text is None:
        return None
    return el.text.strip() or None


def _bool(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes"}


def _num(raw: str | None) -> float | None:
    if not raw or raw.strip().lower() == "indefinite":
        return None
    cleaned = raw.replace(",", "").replace("$", "").strip()
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _date_window(days_back: int) -> tuple[str, str]:
    end = date.today()
    start = end - timedelta(days=_clamp(days_back, 1, MAX_DAYS_BACK))
    return start.isoformat(), end.isoformat()


def _filing_url(cik: str, adsh: str, filename: str = "", xsl: str | None = None) -> str:
    cik_num = "".join(ch for ch in str(cik or "") if ch.isdigit()).lstrip("0")
    adsh_clean = str(adsh or "").strip()
    adsh_nodash = adsh_clean.replace("-", "")
    if not cik_num or not adsh_nodash:
        return ""
    fn = filename.strip().lstrip("/")
    xsl_clean = (xsl or "").strip().strip("/")
    if xsl_clean and fn:
        fn = f"{xsl_clean}/{fn}"
    elif not fn:
        fn = f"{adsh_clean}-index.htm"
    return SEC_ARCHIVE_URL.format(cik_num=cik_num, adsh_nodash=adsh_nodash, filename=fn)


def _handle_http_errors(fn: Any) -> Any:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return await fn(*args, **kwargs)
        except httpx.HTTPStatusError as exc:
            return _json({"error": f"SEC EDGAR returned HTTP {exc.response.status_code}."})
        except httpx.RequestError as exc:
            return _json({"error": f"Network request failed: {type(exc).__name__}."})

    return wrapper


def _sec_headers(accept: str) -> dict[str, str]:
    ua = os.getenv("SEC_USER_AGENT", "").strip() or DEFAULT_SEC_UA
    return {"User-Agent": ua, "Accept": accept}


async def _pace() -> None:
    global _last_req_at, _pacer_lock, _pacer_loop
    loop = asyncio.get_running_loop()
    if _pacer_lock is None or _pacer_loop is not loop:
        _pacer_lock = asyncio.Lock()
        _pacer_loop = loop
    async with _pacer_lock:
        wait = _last_req_at + SEC_REQUEST_INTERVAL - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_req_at = time.monotonic()


async def _http_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    accept: str = "application/json, application/xml, */*",
    timeout: float = 25.0,
    client: httpx.AsyncClient | None = None,
) -> httpx.Response:
    headers = _sec_headers(accept)

    async def _send(c: httpx.AsyncClient) -> httpx.Response:
        await _pace()
        resp = await c.get(url, params=params, headers=headers, timeout=timeout)
        if resp.status_code == 429:
            await asyncio.sleep(1.0)
            await _pace()
            resp = await c.get(url, params=params, headers=headers, timeout=timeout)
        resp.raise_for_status()
        return resp

    if client is not None:
        return await _send(client)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as own_client:
        return await _send(own_client)


async def _efts_search(
    client: httpx.AsyncClient,
    params: dict[str, Any],
) -> tuple[list[dict[str, Any]], int]:
    resp = await _http_get(SEC_EFTS_URL, params=params, accept="application/json", client=client)
    hits_obj = resp.json().get("hits") or {}
    batch = hits_obj.get("hits") or []
    total_obj = hits_obj.get("total")
    total = int(total_obj.get("value", 0)) if isinstance(total_obj, dict) else int(total_obj or 0)
    return batch, total


# --- Form 4 ---


def _clean_ticker(raw: str | None) -> str | None:
    if not raw:
        return None
    val = raw.strip().strip("[]()").upper()
    if ":" in val:
        val = val.split(":", 1)[1].strip()
    return None if val in _EMPTY_TICKERS else val


def _detect_10b51(root: ET.Element) -> bool:
    if _bool(_txt(root, "aff10b5One")):
        return True
    for fn in root.findall("footnotes/footnote"):
        text = "".join(fn.itertext()).strip()
        if text and _RE_10B51.search(text) and not _RE_10B51_NEG.search(text):
            return True
    return False


def _parse_form_4_xml(
    xml_text: str,
    *,
    accession_number: str,
    filing_date: str | None,
    url: str,
) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    issuer = root.find("issuer")
    issuer_cik_raw = _txt(issuer, "issuerCik")
    issuer_cik = issuer_cik_raw.zfill(10) if issuer_cik_raw else None
    issuer_name = _txt(issuer, "issuerName") or ""
    ticker = _clean_ticker(_txt(issuer, "issuerTradingSymbol"))

    owner_names: list[str] = []
    is_director = False
    is_ten_pct = False
    officer_title: str | None = None
    other_text: str | None = None

    for owner in root.findall("reportingOwner"):
        name = _txt(owner, "reportingOwnerId/rptOwnerName")
        if name and name not in owner_names:
            owner_names.append(name)
        rel = owner.find("reportingOwnerRelationship")
        is_director = is_director or _bool(_txt(rel, "isDirector"))
        is_ten_pct = is_ten_pct or _bool(_txt(rel, "isTenPercentOwner"))
        officer_title = officer_title or _txt(rel, "officerTitle")
        other_text = other_text or _txt(rel, "otherText")

    insider_title = officer_title
    if not insider_title:
        roles = [r for flag, r in ((is_director, "Director"), (is_ten_pct, "10% Owner")) if flag]
        insider_title = " / ".join(roles) if roles else other_text

    resolved_date = filing_date or _txt(root, "periodOfReport") or _txt(root, "ownerSignature/signatureDate")
    is_10b51 = _detect_10b51(root)
    insider_name = ", ".join(owner_names)

    rows: list[dict[str, Any]] = []
    for tx in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = (_txt(tx, "transactionCoding/transactionCode") or "").upper()
        shares = _num(_txt(tx, "transactionAmounts/transactionShares/value"))
        price = _num(_txt(tx, "transactionAmounts/transactionPricePerShare/value"))
        value_usd = round(shares * price, 2) if (shares is not None and price is not None) else None
        rows.append(
            {
                "ticker": ticker,
                "issuer": issuer_name,
                "issuer_cik": issuer_cik,
                "insider_name": insider_name,
                "insider_title": insider_title,
                "transaction_code": code,
                "transaction_label": TX_CODE_LABELS.get(code, code),
                "shares": shares,
                "price_usd": price,
                "value_usd": value_usd,
                "shares_owned_after": _num(
                    _txt(tx, "postTransactionAmounts/sharesOwnedFollowingTransaction/value")
                ),
                "is_10b5_1": is_10b51,
                "transaction_date": _txt(tx, "transactionDate/value"),
                "filing_date": resolved_date,
                "accession_number": accession_number,
                "url": url,
            }
        )
    return rows


async def _fetch_form_4_hit(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    hit: dict[str, Any],
) -> tuple[bool, list[dict[str, Any]]]:
    src = hit.get("_source") or {}
    adsh = str(src.get("adsh") or "").strip()
    hit_id = str(hit.get("_id") or "")
    filename = hit_id.split(":", 1)[1].strip() if ":" in hit_id else ""
    if not adsh or not filename.lower().endswith(".xml"):
        return False, []

    file_date = str(src.get("file_date") or "").strip() or None
    xsl = str(src.get("xsl") or "").strip() or None
    seen_ciks: set[str] = set()

    async with sem:
        for raw_cik in src.get("ciks") or []:
            cik_num = str(raw_cik or "").strip().lstrip("0")
            if not cik_num or cik_num in seen_ciks:
                continue
            seen_ciks.add(cik_num)
            xml_url = _filing_url(cik_num, adsh, filename)
            try:
                resp = await _http_get(xml_url, accept="application/xml, text/xml, */*", timeout=18.0, client=client)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    continue
                return False, []
            except httpx.RequestError:
                return False, []
            try:
                rows = _parse_form_4_xml(
                    resp.text,
                    accession_number=adsh,
                    filing_date=file_date,
                    url=_filing_url(cik_num, adsh, filename if xsl else "", xsl=xsl),
                )
            except ET.ParseError:
                return False, []
            return True, rows
    return False, []


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_form_4_insider_trades(
    query: str = "",
    transaction_code: str = "",
    days_back: int = 14,
    limit: int = 10,
) -> str:
    """Search SEC EDGAR Form 4 non-derivative insider transactions."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    code = transaction_code.strip().upper()
    if code and code not in TX_CODE_LABELS:
        return _json({"error": f"Invalid transaction_code. Expected one of {sorted(TX_CODE_LABELS)}."})

    start_dt, end_dt = _date_window(days_back)
    q = query.strip()
    params: dict[str, Any] = {
        "forms": "4",
        "dateRange": "custom",
        "startdt": start_dt,
        "enddt": end_dt,
        "from": 0,
        "size": EFTS_PAGE_SIZE,
    }
    if q:
        params["q"] = q

    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        hits, _ = await _efts_search(client, params)

        candidates: list[dict[str, Any]] = []
        seen_adsh: set[str] = set()
        for hit in hits:
            src = hit.get("_source") or {}
            adsh = str(src.get("adsh") or "").strip()
            hit_id = str(hit.get("_id") or "")
            if not adsh or adsh in seen_adsh or not hit_id.lower().endswith(".xml"):
                continue
            seen_adsh.add(adsh)
            candidates.append(hit)

        # EFTS ranks `q=` results by relevance; sort newest-first before fetching XML.
        if q:
            candidates.sort(key=lambda h: str((h.get("_source") or {}).get("file_date") or ""), reverse=True)

        max_fetches = min(len(candidates), min(50, max(20, cap * (3 if code else 2))))
        sem = asyncio.Semaphore(4)
        results: list[dict[str, Any]] = []
        filings_parsed = 0

        for i in range(0, max_fetches, 8):
            if len(results) >= cap:
                break
            batch = candidates[i : i + 8]
            fetched = await asyncio.gather(*(_fetch_form_4_hit(client, sem, h) for h in batch))
            for ok, rows in fetched:
                if ok:
                    filings_parsed += 1
                for row in rows:
                    if code and row["transaction_code"] != code:
                        continue
                    results.append(row)
                    if len(results) >= cap:
                        break
                if len(results) >= cap:
                    break

    return _json(
        {
            "source": "SEC EDGAR Form 4",
            "date_range": {"start": start_dt, "end": end_dt},
            "filings_parsed": filings_parsed,
            "returned": len(results),
            "results": results,
        }
    )


# --- Form 13F-HR ---


def _pick_efts_cik(hits: list[dict[str, Any]], query: str) -> str | None:
    tokens = [t for t in _norm(query).split() if len(t) >= 2 and t not in _ORG_SUFFIXES]
    best: tuple[int, str, str] | None = None
    for hit in hits:
        src = hit.get("_source") or {}
        ciks = [str(c).strip() for c in (src.get("ciks") or []) if str(c).strip().isdigit()]
        if not ciks:
            continue
        names_norm = " ".join(_norm(str(n)) for n in (src.get("display_names") or []))
        score = sum(1 for tok in tokens if tok in names_norm)
        if tokens and score == 0:
            continue
        cand = (score, str(src.get("file_date") or ""), ciks[0].zfill(10))
        if best is None or cand > best:
            best = cand
    return best[2] if best else None


async def _resolve_manager_cik(client: httpx.AsyncClient, query: str) -> str | None:
    m = _RE_CIK.match(query)
    if m:
        return m.group(1).zfill(10)
    for key, val in (("entityName", query), ("q", f'"{query}"')):
        hits, _ = await _efts_search(client, {"forms": "13F-HR", key: val, "from": 0, "size": 25})
        found = _pick_efts_cik(hits, query)
        if found:
            return found
    return None


def _extract_13f_filings(block: dict[str, Any]) -> list[dict[str, str]]:
    forms = block.get("form") or []
    filing_dates = block.get("filingDate") or []
    report_dates = block.get("reportDate") or []
    accessions = block.get("accessionNumber") or []
    out: list[dict[str, str]] = []
    for i, form in enumerate(forms):
        if form not in ("13F-HR", "13F-HR/A"):
            continue
        acc = str(accessions[i]).strip() if i < len(accessions) else ""
        if acc:
            out.append(
                {
                    "form": str(form),
                    "filing_date": str(filing_dates[i]).strip() if i < len(filing_dates) else "",
                    "report_date": str(report_dates[i]).strip() if i < len(report_dates) else "",
                    "accession_number": acc,
                }
            )
    return out


def _is_restatement(primary_xml: str) -> bool:
    try:
        root = ET.fromstring(primary_xml)
    except ET.ParseError:
        return False
    for el in root.iter():
        lname = _local(el.tag).lower()
        text = (el.text or "").strip().upper()
        if lname == "amendmenttype" and text:
            return "RESTATEMENT" in text
        if lname == "isrestatement" and text:
            return text in {"1", "TRUE", "YES"}
    return False


def _select_infotable_xmls(index_payload: dict[str, Any]) -> list[str]:
    items = (index_payload.get("directory") or {}).get("item") or []
    non_primary: list[tuple[int, str]] = []
    has_primary = False
    for it in items:
        name = str(it.get("name") or "").strip()
        lower = name.lower()
        if not lower.endswith(".xml"):
            continue
        if lower == "primary_doc.xml":
            has_primary = True
            continue
        try:
            size = int(it.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        non_primary.append((size, name))
    non_primary.sort(key=lambda pair: pair[0], reverse=True)
    ordered = [name for _, name in non_primary]
    if has_primary:
        ordered.append("primary_doc.xml")
    return ordered


def _parse_13f_xml(
    xml_text: str,
    *,
    manager: str,
    filing_date: str,
    report_date: str,
    url: str,
) -> tuple[list[dict[str, Any]], int]:
    root = ET.fromstring(xml_text)
    multiplier = 1000 if (filing_date and filing_date < SEC_EXACT_USD_CUTOFF) else 1
    grouped: dict[tuple[Any, ...], dict[str, Any]] = {}

    for el in root.iter():
        if _local(el.tag).lower() != "infotable":
            continue
        issuer = ""
        title_class = ""
        cusip: str | None = None
        value_usd = 0
        shares = 0
        shares_type: str | None = None
        put_call: str | None = None

        for child in el:
            cname = _local(child.tag).lower()
            text = (child.text or "").strip()
            if cname == "nameofissuer":
                issuer = text
            elif cname == "titleofclass":
                title_class = text
            elif cname == "cusip":
                cusip = text.upper() or None
            elif cname == "value":
                n = _num(text)
                value_usd = int(round(n)) * multiplier if n is not None else 0
            elif cname == "shrsorprnamt":
                for sub in child:
                    sname = _local(sub.tag).lower()
                    stext = (sub.text or "").strip()
                    if sname == "sshprnamt":
                        n = _num(stext)
                        shares = int(round(n)) if n is not None else 0
                    elif sname == "sshprnamttype":
                        shares_type = stext.upper() or None
            elif cname == "putcall":
                val = text.upper()
                put_call = val if val in ("PUT", "CALL") else None

        if not issuer and not cusip:
            continue

        key: tuple[Any, ...] = (
            (cusip, shares_type, put_call)
            if cusip
            else (issuer.upper(), title_class.upper(), shares_type, put_call)
        )
        if key not in grouped:
            grouped[key] = {
                "manager": manager,
                "issuer": issuer,
                "cusip": cusip,
                "value_usd": value_usd,
                "shares": shares,
                "shares_type": shares_type,
                "put_call": put_call,
                "portfolio_weight_pct": 0.0,
                "filing_date": filing_date or None,
                "report_date": report_date or None,
                "url": url,
            }
        else:
            grouped[key]["value_usd"] += value_usd
            grouped[key]["shares"] += shares

    rows = list(grouped.values())
    total_value = sum(r["value_usd"] for r in rows)
    if total_value > 0:
        for r in rows:
            r["portfolio_weight_pct"] = round((r["value_usd"] / total_value) * 100.0, 4)
    return rows, total_value


async def _resolve_ticker_title(client: httpx.AsyncClient, ticker: str) -> str | None:
    global _ticker_cache
    now = time.monotonic()
    if _ticker_cache is None or now >= _ticker_cache[0]:
        try:
            resp = await _http_get(SEC_TICKERS_URL, accept="application/json", timeout=20.0, client=client)
            mapping = {
                str(entry.get("ticker") or "").upper(): str(entry.get("title") or "")
                for entry in (resp.json() or {}).values()
                if isinstance(entry, dict) and entry.get("ticker")
            }
        except httpx.HTTPError:
            return None
        _ticker_cache = (now + TICKERS_TTL_SECONDS, mapping)
    title = _ticker_cache[1].get(ticker.upper())
    if not title:
        return None
    words = [w for w in _norm(title).split() if w not in _ORG_SUFFIXES]
    return " ".join(words) or _norm(title)


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_form_13f_holdings(
    manager: str = "Berkshire Hathaway",
    ticker_or_issuer: str = "",
    limit: int = 15,
) -> str:
    """Search the latest SEC Form 13F-HR holdings for an institutional manager."""
    mgr_query = manager.strip()
    if not mgr_query:
        return _json({"error": "Provide a manager name or CIK."})
    cap = _clamp(limit, 1, MAX_LIMIT)

    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        cik10 = await _resolve_manager_cik(client, mgr_query)
        if not cik10:
            return _json({"error": f"No Form 13F-HR filer found for '{mgr_query}'."})

        sub = (await _http_get(SEC_SUBMISSIONS_URL.format(cik10=cik10), accept="application/json", client=client)).json()
        manager_name = str(sub.get("name") or mgr_query).strip()
        filings_obj = sub.get("filings") or {}
        candidates = _extract_13f_filings(filings_obj.get("recent") or {})
        if not candidates:
            for entry in (filings_obj.get("files") or [])[:3]:
                fname = str(entry.get("name") or "").strip()
                if not fname:
                    continue
                arch = (await _http_get(f"https://data.sec.gov/submissions/{fname}", accept="application/json", client=client)).json()
                candidates = _extract_13f_filings(arch)
                if candidates:
                    break
        if not candidates:
            return _json({"error": f"No Form 13F-HR filing found for {manager_name} (CIK {cik10})."})

        filing = candidates[0]
        if filing["form"] == "13F-HR/A":
            same_period = next(
                (c for c in candidates[1:] if c["form"] == "13F-HR" and c["report_date"] == filing["report_date"]),
                None,
            )
            if same_period is not None:
                try:
                    prim = await _http_get(
                        _filing_url(cik10, filing["accession_number"], "primary_doc.xml"),
                        accept="application/xml, text/xml, */*",
                        client=client,
                    )
                    if not _is_restatement(prim.text):
                        filing = same_period
                except httpx.HTTPError:
                    filing = same_period

        acc = filing["accession_number"]
        idx = (await _http_get(_filing_url(cik10, acc, "index.json"), accept="application/json", client=client)).json()
        filing_url = _filing_url(cik10, acc)

        rows: list[dict[str, Any]] = []
        total_value = 0
        for xml_name in _select_infotable_xmls(idx):
            try:
                xml_resp = await _http_get(
                    _filing_url(cik10, acc, xml_name),
                    accept="application/xml, text/xml, */*",
                    timeout=35.0,
                    client=client,
                )
                rows, total_value = _parse_13f_xml(
                    xml_resp.text,
                    manager=manager_name,
                    filing_date=filing["filing_date"],
                    report_date=filing["report_date"],
                    url=filing_url,
                )
            except (httpx.HTTPError, ET.ParseError):
                continue
            if rows:
                break

        needle = ticker_or_issuer.strip().upper()
        matched = rows
        if needle:
            matched = [
                r for r in rows
                if needle in (r["issuer"] or "").upper() or needle in (r["cusip"] or "").upper()
            ]
            if not matched and re.fullmatch(r"[A-Z0-9.-]{1,6}", needle):
                resolved = await _resolve_ticker_title(client, needle)
                if resolved:
                    matched = [r for r in rows if resolved in _norm(r["issuer"] or "")]

    matched.sort(key=lambda r: (-r["value_usd"], (r["issuer"] or "").upper()))
    return _json(
        {
            "source": "SEC EDGAR Form 13F-HR",
            "manager": manager_name,
            "manager_cik": cik10,
            "form": filing["form"],
            "filing_date": filing["filing_date"],
            "report_date": filing["report_date"],
            "accession_number": acc,
            "total_portfolio_value_usd": total_value,
            "total_holdings": len(rows),
            "matched_holdings": len(matched),
            "returned": min(len(matched), cap),
            "results": matched[:cap],
        }
    )


# --- Form 8-K ---


def _parse_display_name(display_names: list[str] | str | None) -> tuple[str, str | None]:
    raw = ""
    if isinstance(display_names, list):
        raw = next((str(x).strip() for x in display_names if str(x or "").strip()), "")
    elif display_names:
        raw = str(display_names).strip()
    if not raw:
        return "", None

    cleaned = _RE_TRAILING_CIK.sub("", raw).strip()
    ticker: str | None = None
    m = _RE_TRAILING_PARENS.search(cleaned)
    if m:
        tokens = [t.strip() for t in m.group(1).split(",") if t.strip()]
        if tokens and all(_RE_TICKER_TOKEN.match(t) and any("A" <= ch <= "Z" for ch in t) for t in tokens):
            ticker = tokens[0]
            cleaned = cleaned[: m.start()].strip()
    return " ".join(cleaned.split()), ticker


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_form_8k_events(
    query: str = "",
    item_code: str = "",
    days_back: int = 30,
    limit: int = 10,
) -> str:
    """Search SEC EDGAR Form 8-K current reports and material events."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    code = _RE_ITEM_PREFIX.sub("", item_code.strip()).strip()
    if code and not _RE_ITEM_CODE.match(code):
        return _json({"error": "Invalid item_code format. Expected X.XX (for example 1.05 or 5.02)."})

    start_dt, end_dt = _date_window(days_back)
    q_clean = query.strip()
    # Avoid EFTS `items=` parameter because Akamai CDN caches collide across item values.
    if code:
        efts_q = f'"Item {code}" {q_clean}' if q_clean else f'"Item {code}"'
    else:
        efts_q = q_clean

    by_adsh: dict[str, tuple[bool, dict[str, Any]]] = {}
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        for page in range(2):
            params: dict[str, Any] = {
                "forms": "8-K",
                "dateRange": "custom",
                "startdt": start_dt,
                "enddt": end_dt,
                "from": page * EFTS_PAGE_SIZE,
                "size": EFTS_PAGE_SIZE,
            }
            if efts_q:
                params["q"] = efts_q
            hits, total = await _efts_search(client, params)
            for hit in hits:
                src = hit.get("_source") or {}
                adsh = str(src.get("adsh") or "").strip()
                if not adsh:
                    continue
                items = list(dict.fromkeys(_RE_ITEM_PREFIX.sub("", str(x).strip()).strip() for x in (src.get("items") or []) if str(x).strip()))
                if code and code not in items:
                    continue
                ciks = src.get("ciks") or []
                cik_digits = "".join(ch for ch in str(ciks[0] if ciks else "") if ch.isdigit())
                cik = cik_digits.zfill(10) if cik_digits else None
                company, ticker = _parse_display_name(src.get("display_names"))
                hit_id = str(hit.get("_id") or "")
                doc = hit_id.split(":", 1)[1].strip() if ":" in hit_id else ""
                file_type = str(src.get("file_type") or "").strip().upper()
                is_primary = file_type in {"8-K", "8-K/A"} or src.get("sequence") == 1
                prev = by_adsh.get(adsh)
                if prev is not None and (prev[0] or not is_primary):
                    continue
                by_adsh[adsh] = (
                    is_primary,
                    {
                        "company": company,
                        "ticker": ticker,
                        "cik": cik,
                        "form": str(src.get("form") or "8-K").strip().upper(),
                        "items": items,
                        "item_labels": [ITEM_LABELS.get(c, f"Item {c}") for c in items],
                        "filing_date": str(src.get("file_date") or "").strip() or None,
                        "period_ending": str(src.get("period_ending") or "").strip() or None,
                        "accession_number": adsh,
                        "url": _filing_url(cik or "", adsh, doc),
                    },
                )
            if not efts_q or len(hits) < EFTS_PAGE_SIZE or (page + 1) * EFTS_PAGE_SIZE >= total or len(by_adsh) >= cap * 2:
                break

    ordered = [rec for _, rec in by_adsh.values()]
    ordered.sort(key=lambda r: (r["filing_date"] or "", r["accession_number"]), reverse=True)
    return _json(
        {
            "source": "SEC EDGAR Form 8-K",
            "date_range": {"start": start_dt, "end": end_dt},
            "total_matches": len(ordered),
            "returned": min(len(ordered), cap),
            "results": ordered[:cap],
        }
    )


# --- Form D ---


def _parse_form_d_xml(
    xml_text: str,
    *,
    accession_number: str,
    filing_date: str | None,
    url: str,
) -> dict[str, Any]:
    root = ET.fromstring(xml_text)
    issuer = root.find("primaryIssuer")
    addr = issuer.find("issuerAddress") if issuer is not None else None
    offering = root.find("offeringData")
    sales = offering.find("offeringSalesAmounts") if offering is not None else None
    sig = offering.find("signatureBlock/signature") if offering is not None else None

    cik_raw = _txt(issuer, "cik")
    cik = cik_raw.zfill(10) if cik_raw else None

    executives: list[str] = []
    for rp in root.findall("relatedPersonsList/relatedPersonInfo"):
        parts = (
            _txt(rp, "relatedPersonName/firstName"),
            _txt(rp, "relatedPersonName/middleName"),
            _txt(rp, "relatedPersonName/lastName"),
        )
        full = " ".join(p for p in parts if p)
        if full:
            executives.append(full)

    exemptions = [
        EXEMPTION_MAP.get(el.text.strip(), el.text.strip())
        for el in (offering.findall("federalExemptionsExclusions/item") if offering is not None else [])
        if el.text and el.text.strip()
    ]

    return {
        "issuer": _txt(issuer, "entityName") or "",
        "cik": cik,
        "industry_group": _txt(offering, "industryGroup/industryGroupType"),
        "state": _txt(addr, "stateOrCountry"),
        "city": _txt(addr, "city"),
        "amount_sold_usd": _num(_txt(sales, "totalAmountSold")),
        "target_offering_usd": _num(_txt(sales, "totalOfferingAmount")),
        "exemptions": exemptions,
        "executives": executives,
        "phone": _txt(issuer, "issuerPhoneNumber"),
        "filing_date": filing_date or _txt(sig, "signatureDate"),
        "accession_number": accession_number,
        "url": url,
    }


async def _fetch_form_d_hit(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    hit: dict[str, Any],
) -> dict[str, Any] | None:
    src = hit.get("_source") or {}
    adsh = str(src.get("adsh") or "").strip()
    ciks = src.get("ciks") or []
    cik = str(ciks[0]) if ciks else ""
    xml_url = _filing_url(cik, adsh, "primary_doc.xml")
    if not xml_url:
        return None
    xsl = str(src.get("xsl") or "").strip() or None
    file_date = str(src.get("file_date") or "").strip() or None
    async with sem:
        try:
            resp = await _http_get(xml_url, accept="application/xml, text/xml, */*", timeout=18.0, client=client)
            return _parse_form_d_xml(
                resp.text,
                accession_number=adsh,
                filing_date=file_date,
                url=_filing_url(cik, adsh, "primary_doc.xml", xsl=xsl),
            )
        except (httpx.HTTPError, ET.ParseError):
            return None


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_form_d_fundings(
    query: str = "",
    state: str = "",
    days_back: int = 30,
    exclude_pooled_funds: bool = True,
    limit: int = 10,
) -> str:
    """Search SEC EDGAR Form D private placement and startup funding filings."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    st_filter = state.strip().upper()
    start_dt, end_dt = _date_window(days_back)
    q = query.strip()

    candidates: list[dict[str, Any]] = []
    seen_adsh: set[str] = set()
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        for page in range(2):
            params: dict[str, Any] = {
                "forms": "D",
                "dateRange": "custom",
                "startdt": start_dt,
                "enddt": end_dt,
                "from": page * EFTS_PAGE_SIZE,
                "size": EFTS_PAGE_SIZE,
            }
            if q:
                params["q"] = q
            hits, total = await _efts_search(client, params)
            for hit in hits:
                src = hit.get("_source") or {}
                adsh = str(src.get("adsh") or "").strip()
                if not adsh or adsh in seen_adsh:
                    continue
                if st_filter:
                    biz_states = {str(s).upper() for s in (src.get("biz_states") or []) if s}
                    if biz_states and st_filter not in biz_states:
                        continue
                seen_adsh.add(adsh)
                candidates.append(hit)
            if len(hits) < EFTS_PAGE_SIZE or (page + 1) * EFTS_PAGE_SIZE >= total or len(candidates) >= cap * 3:
                break

        if q:
            candidates.sort(key=lambda h: str((h.get("_source") or {}).get("file_date") or ""), reverse=True)

        max_fetches = min(len(candidates), min(50, max(20, cap * (4 if (st_filter or exclude_pooled_funds) else 2))))
        sem = asyncio.Semaphore(4)
        results: list[dict[str, Any]] = []
        filings_parsed = 0

        for i in range(0, max_fetches, 8):
            if len(results) >= cap:
                break
            batch = candidates[i : i + 8]
            parsed = await asyncio.gather(*(_fetch_form_d_hit(client, sem, h) for h in batch))
            for row in parsed:
                if row is None:
                    continue
                filings_parsed += 1
                if exclude_pooled_funds and "pooled investment" in (row["industry_group"] or "").lower():
                    continue
                if st_filter and (row["state"] or "").upper() != st_filter:
                    continue
                results.append(row)
                if len(results) >= cap:
                    break

    return _json(
        {
            "source": "SEC EDGAR Form D",
            "date_range": {"start": start_dt, "end": end_dt},
            "filings_parsed": filings_parsed,
            "returned": len(results),
            "results": results,
        }
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
