"""Czech public registers for checking business partners (room "Prověrka partnerů") – official machine APIs only.

  ARES (ares.gov.cz)        company: existence, founding date, CZ-NACE, seat, which registers it is in
  ARES VR                   commercial register extract: statutory body (directors), liquidation
  ADIS (adisrws.mfcr.cz)    VAT register: unreliable VAT payer, published bank accounts
  ISIR WS (isir.justice.cz:8443/isir_cuzk_ws)  insolvency proceedings of the company and of its directors

Not automated on purpose: the filed annual accounts (Sbírka listin at or.justice.cz – its robots.txt forbids
robots under /ias/) – the report links the page for a person to look.

The traffic light is decided HERE by fixed rules, never by a model:
  red     the company does not exist / was dissolved, it or a current director is in a running insolvency,
          unreliable VAT payer
  orange  founded less than 6 months ago, in liquidation, an earlier (finished) insolvency of it or a director,
          a register did not answer (could not check everything)
  green   none of the above
Personal data: directors are returned by name only (birth dates are used for the insolvency match and dropped).
Tests replace TRANSPORT with an httpx.MockTransport.
"""

import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from typing import Any

import httpx

from . import webpolicy

TRANSPORT: httpx.AsyncBaseTransport | None = None
ARES = "https://ares.gov.cz/ekonomicke-subjekty-v-be/rest"
ADIS = "https://adisrws.mfcr.cz/dpr/axis2/services/rozhraniCRPDPH.rozhraniCRPDPHSOAP"
ISIR = "https://isir.justice.cz:8443/isir_cuzk_ws/IsirWsCuzkService"
INTERVAL = 0.5  # seconds between calls to one register
YOUNG_DAYS = 183
# Case states (druhStavKonkursu) of proceedings that are over or were entered by mistake.
FINISHED = {"ODSKRTNUTA", "VYRIZENA", "PRAVOMOCNA", "ZRUSENO VS", "MYLNY ZAP.", "K-PO ZRUŠ.", "ZRUŠENO VS"}


class RegistryError(Exception):
    pass


def normalize_ico(value: Any) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if not digits or len(digits) > 8:
        raise RegistryError(f"'{value}' is not an IČO (up to 8 digits)")
    return digits.zfill(8)


async def _call(client: httpx.AsyncClient, method: str, url: str, **kw) -> httpx.Response:
    """One request, retried once after a short pause when the register hiccups (timeout, 5xx)."""
    for attempt in (1, 2):
        await webpolicy.wait_turn(url, INTERVAL if attempt == 1 else 2.0)
        try:
            r = await client.request(method, url, **kw)
            if r.status_code < 500 or attempt == 2:
                return r
        except httpx.TransportError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


async def _get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    return await _call(client, "GET", url)


async def _post(client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
    return await _call(client, "POST", url, **kw)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=25, headers={"User-Agent": webpolicy.USER_AGENT})


async def ares(ico: str) -> dict[str, Any] | None:
    async with _client() as c:
        r = await _get(c, f"{ARES}/ekonomicke-subjekty/{ico}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


async def ares_vr(ico: str) -> dict[str, Any] | None:
    async with _client() as c:
        r = await _get(c, f"{ARES}/ekonomicke-subjekty-vr/{ico}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    data = r.json()
    records = data.get("zaznamy") or []
    return next((z for z in records if z.get("primarniZaznam")), records[0] if records else None)


def directors(vr: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Current members of statutory bodies (people): name, surname, birth date (for the ISIR match only)."""
    out = []
    for organ in (vr or {}).get("statutarniOrgany") or []:
        if organ.get("datumVymazu"):
            continue
        for member in organ.get("clenoveOrganu") or []:
            person = member.get("fyzickaOsoba")
            if member.get("datumVymazu") or not person:
                continue
            out.append(
                {
                    "jmeno": person.get("jmeno", ""),
                    "prijmeni": person.get("prijmeni", ""),
                    "narozeni": person.get("datumNarozeni", ""),
                    "funkce": ((member.get("clenstvi") or {}).get("funkce") or {}).get("nazev")
                    or member.get("nazevAngazma", ""),
                }
            )
    return out


async def vat_status(dic: str) -> dict[str, Any] | None:
    """{'nespolehlivy': bool, 'ucty': [...], 'cislo_fu': ...}; None = not a VAT payer."""
    number = re.sub(r"\D", "", dic)
    body = (
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:roz="http://adis.mfcr.cz/rozhraniCRPDPH/"><soapenv:Body><roz:StatusNespolehlivyPlatceRequest>'
        f"<roz:dic>{number}</roz:dic></roz:StatusNespolehlivyPlatceRequest></soapenv:Body></soapenv:Envelope>"
    )
    async with _client() as c:
        r = await _post(c, ADIS, content=body.encode(), headers={"Content-Type": "text/xml; charset=utf-8"})
    r.raise_for_status()
    root = ET.fromstring(r.content)
    payer = next((el for el in root.iter() if el.tag.endswith("statusPlatceDPH")), None)
    if payer is None:
        return None
    flag = payer.get("nespolehlivyPlatce", "")
    if flag == "NENALEZEN":
        return None
    accounts = []
    for acc in payer.iter():
        tag = acc.tag.rsplit("}", 1)[-1]
        if tag == "standardniUcet":
            prefix = acc.get("predcisli")
            accounts.append(f"{prefix + '-' if prefix else ''}{acc.get('cislo')}/{acc.get('kodBanky')}")
        elif tag == "nestandardniUcet":
            accounts.append(acc.get("cislo", ""))
    return {"nespolehlivy": flag == "ANO", "ucty": accounts, "cislo_fu": payer.get("cisloFu")}


async def isir(ic: str = "", surname: str = "", name: str = "", born: str = "") -> list[dict[str, Any]]:
    """Insolvency proceedings (current and finished) of a company (ic) or a person (surname + name + born)."""
    parts = []
    if ic:
        parts.append(f"<ic>{ic}</ic>")
    if surname:
        parts.append(f"<nazevOsoby>{_xml(surname)}</nazevOsoby>")
        if name:
            parts.append(f"<jmeno>{_xml(name)}</jmeno>")
        if born:
            parts.append(f"<datumNarozeni>{born[:10]}</datumNarozeni>")
    parts.append("<maxPocetVysledku>50</maxPocetVysledku>")
    if surname:
        parts.append("<vyhledatPresnouShoduJmen>T</vyhledatPresnouShoduJmen>")
    body = (
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:typ="http://isirws.cca.cz/types/"><soapenv:Body><typ:getIsirWsCuzkDataRequest>'
        + "".join(parts)
        + "</typ:getIsirWsCuzkDataRequest></soapenv:Body></soapenv:Envelope>"
    )
    async with _client() as c:
        r = await _post(c, ISIR, content=body.encode(), headers={"Content-Type": "text/xml; charset=utf-8"})
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter():
        if not item.tag.endswith("data") or item.find("bcVec") is None:
            continue
        values = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in item}

        def get(tag: str, values=values) -> str:
            return values.get(tag, "")

        if born and get("datumNarozeni")[:10] and get("datumNarozeni")[:10] != born[:10]:
            continue  # same name, another person
        if ic and get("ic") and get("ic") != ic:
            continue
        out.append(
            {
                "spisova_znacka": f"{get('cisloSenatu')} {get('druhVec')} {get('bcVec')}/{get('rocnik')}",
                "soud": get("nazevOrganizace"),
                "stav": get("druhStavKonkursu"),
                "probiha": not get("datumPmUkonceniUpadku") and get("druhStavKonkursu").upper() not in FINISHED,
                "url": get("urlDetailRizeni"),
            }
        )
    return out


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Legal forms of natural persons (OSVČ etc.) – rejected in the privacy mode (legal persons only).
NATURAL_PERSON_FORMS = {"100", "101", "102", "103", "104", "105", "106", "107", "108"}
# ČSÚ code list "Kategorie počtu zaměstnanců" (as returned by ARES RES).
EMPLOYEES = {
    "000": "bez zaměstnanců",
    "110": "1–5",
    "120": "6–9",
    "210": "10–19",
    "220": "20–24",
    "230": "25–49",
    "240": "50–99",
    "310": "100–199",
    "320": "200–249",
    "330": "250–499",
    "340": "500–999",
    "410": "1000–1499",
    "420": "1500–1999",
    "430": "2000–2499",
    "440": "2500–2999",
    "450": "3000–3999",
    "510": "4000–4999",
    "520": "5000–9999",
    "530": "10000 a více",
    "990": "neuvedeno",
}


async def res(ico: str) -> dict[str, Any] | None:
    """ARES RES (statistical register): size category, predominant CZ-NACE."""
    async with _client() as c:
        r = await _get(c, f"{ARES}/ekonomicke-subjekty-res/{ico}")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    records = r.json().get("zaznamy") or []
    return next((z for z in records if z.get("primarniZaznam")), records[0] if records else None)


def employees_label(code: str | None) -> str:
    return EMPLOYEES.get(str(code or ""), "neuvedeno")


async def check_company(ico_value: Any, today: date | None = None, legal_only: bool = False) -> dict[str, Any]:
    """All checks + the traffic light with reasons and sources.

    legal_only: privacy mode for client checks – an IČO of a natural person (OSVČ) is refused and no names of
    people (directors) are returned; their insolvency still counts, reported as "jednatel" without the name.
    """
    today = today or datetime.now(UTC).date()
    ico = normalize_ico(ico_value)
    red: list[str] = []
    orange: list[str] = []
    sources = [f"https://ares.gov.cz/ekonomicke-subjekty?ico={ico}"]
    result: dict[str, Any] = {"ico": ico, "datum_kontroly": today.isoformat()}

    try:
        es = await ares(ico)
    except (httpx.HTTPError, ValueError) as exc:
        raise RegistryError(f"ARES did not answer ({exc}) – try again later") from exc
    if es is None:
        result.update(semafor="červená", duvody=[f"IČO {ico} v ARES neexistuje"], zdroje=sources)
        return result
    if legal_only and str(es.get("pravniForma") or "") in NATURAL_PERSON_FORMS:
        raise RegistryError(f"IČO {ico} patří fyzické osobě (OSVČ) – prověrka pracuje jen s právnickými osobami")
    result["nazev"] = es.get("obchodniJmeno", "")
    result["sidlo"] = (es.get("sidlo") or {}).get("textovaAdresa", "")
    ares_url = f"https://ares.gov.cz/ekonomicke-subjekty?ico={ico}"
    result["zdroje_udaju"] = {"nazev": ares_url, "sidlo": ares_url, "vznik": ares_url, "nace": ares_url}
    try:
        stat = await res(ico)
    except (httpx.HTTPError, ValueError):
        stat = None
    if stat:
        code = (stat.get("statistickeUdaje") or {}).get("kategoriePoctuPracovniku")
        result["zamestnanci"] = employees_label(code)
        result["nace_prevazujici"] = stat.get("czNacePrevazujici")
        result["zdroje_udaju"]["zamestnanci"] = ares_url
    result["vznik"] = es.get("datumVzniku")
    result["nace"] = es.get("czNace") or []
    regs = es.get("seznamRegistraci") or {}
    if es.get("datumZaniku"):
        red.append(f"Subjekt zanikl {es['datumZaniku']}")
    elif regs and "AKTIVNI" not in (regs.get("stavZdrojeRos"), regs.get("stavZdrojeVr")):
        # Every active legal person is in the basic register of persons (ROS); only a historical record is left.
        red.append("Subjekt není aktivní v registru osob ani v obchodním rejstříku (jen historický záznam)")
    # A company in liquidation must say so in its name (§ 187 občanského zákoníku).
    if "v likvidaci" in result["nazev"].lower():
        orange.append("Společnost je v likvidaci")
    founded = es.get("datumVzniku")
    if founded:
        age = (today - date.fromisoformat(founded[:10])).days
        if age < YOUNG_DAYS:
            orange.append(f"Firma vznikla {founded[:10]} (méně než 6 měsíců)")

    people: list[dict[str, Any]] = []
    if regs.get("stavZdrojeVr") in ("AKTIVNI", "ZANIKLY"):
        try:
            vr = await ares_vr(ico)
            people = directors(vr)
            sources.append(f"https://or.justice.cz/ias/ui/rejstrik-$firma?ico={ico}")
        except (httpx.HTTPError, ValueError):
            orange.append("Obchodní rejstřík (ARES VR) neodpověděl – jednatelé neověřeni")
    if legal_only:
        result["pocet_clenu_statutarniho_organu"] = len(people)
    else:
        result["jednatele"] = [f"{p['jmeno']} {p['prijmeni']} ({p['funkce']})".strip() for p in people]

    dic = es.get("dic") or (f"CZ{ico}" if regs.get("stavZdrojeDph") == "AKTIVNI" else "")
    if dic:
        try:
            vat = await vat_status(dic)
            result["dph"] = vat or {"platce": False}
            if vat and vat["nespolehlivy"]:
                red.append("Nespolehlivý plátce DPH")
            dph_url = "https://adisspr.mfcr.cz/dpr/DphReg?ZPRAC=FDPHI1&dic=" + re.sub(r"\D", "", dic)
            sources.append(dph_url)
            result["zdroje_udaju"]["dph"] = dph_url
        except (httpx.HTTPError, ET.ParseError):
            orange.append("Registr plátců DPH neodpověděl – neověřeno")
    else:
        result["dph"] = {"platce": False}

    try:
        company_cases = await isir(ic=ico)
        result["insolvence_firmy"] = company_cases
        for case in company_cases:
            (red if case["probiha"] else orange).append(
                f"Insolvence firmy {case['spisova_znacka']} ({'probíhá' if case['probiha'] else 'ukončená'})"
            )
            sources.append(case["url"])
        if regs.get("stavZdrojeIr") == "AKTIVNI" and not company_cases:
            # ARES knows a record (running or finished) that the search did not return: a person must look.
            orange.append("ARES eviduje záznam v insolvenčním rejstříku, který vyhledávání nevrátilo – ověř ručně")
        director_cases = []
        for p in people:
            if not (p["prijmeni"] and p["narozeni"]):
                continue
            for case in await isir(surname=p["prijmeni"], name=p["jmeno"], born=p["narozeni"]):
                who = "(jméno nezveřejněno)" if legal_only else f"{p['jmeno']} {p['prijmeni']}"
                director_cases.append({"osoba": who, **case} if not legal_only else dict(case))
                (red if case["probiha"] else orange).append(
                    f"Insolvence jednatele {who} {case['spisova_znacka']} "
                    f"({'probíhá' if case['probiha'] else 'ukončená'})"
                )
                sources.append(case["url"])
        result["insolvence_jednatelu"] = director_cases
        result["zdroje_udaju"]["insolvence"] = "https://isir.justice.cz/isir/common/index.do"
    except (httpx.HTTPError, ET.ParseError):
        orange.append("Insolvenční rejstřík neodpověděl – neověřeno")

    result["zaverky"] = {
        "stav": "ověř ručně (sbírka listin nemá strojové rozhraní a robots.txt zakazuje automatické čtení)",
        "url": f"https://or.justice.cz/ias/ui/rejstrik-$firma?ico={ico}",
    }
    result["semafor"] = "červená" if red else "oranžová" if orange else "zelená"
    result["duvody"] = red + orange or ["Bez nálezu v ARES, obchodním rejstříku, registru DPH a ISIR"]
    result["zdroje"] = list(dict.fromkeys(sources))
    return result


# --- new companies (lead source) ------------------------------------------------------------------------------

LEGAL_FORMS = ("112", "121", "101")  # s.r.o., a.s., self-employed (OSVČ)
SEARCH_MAX = 1000


async def _search(body: dict[str, Any]) -> tuple[int, list[dict[str, Any]]] | None:
    """(total, subjects) or None when ARES says the query returns too many results."""
    async with _client() as c:
        r = await _post(c, f"{ARES}/ekonomicke-subjekty/vyhledat", json=body)
    data = r.json()
    if r.status_code == 400 and data.get("subKod") == "VYSTUP_PRILIS_MNOHO_VYSLEDKU":
        return None
    if r.status_code >= 400:
        raise RegistryError(f"ARES: {data.get('popis', r.status_code)}")
    return int(data.get("pocetCelkem") or 0), data.get("ekonomickeSubjekty") or []


async def new_companies(
    nace: list[str], town_codes: list[int], since: date, legal_forms: tuple[str, ...] = LEGAL_FORMS
) -> tuple[list[dict[str, Any]], list[str]]:
    """Companies founded on or after `since` with one of the CZ-NACE codes, seated in the towns (RÚIAN codes).
    ARES cannot filter by date and returns at most 1000 rows, so it asks per town and legal form and filters
    here. Returns (companies, notes about queries that were too broad)."""
    found: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    for code in town_codes:
        for form in legal_forms:
            body = {"czNace": nace, "sidlo": {"kodObce": code}, "pravniForma": [form], "pocet": 200, "start": 0}
            got = await _search(body)
            if got is None:
                notes.append(f"obec {code}, právní forma {form}: příliš mnoho výsledků – zpřesni obor")
                continue
            total, items = got
            while len(items) < min(total, SEARCH_MAX):
                body["start"] = len(items)
                more = await _search(body)
                if not more or not more[1]:
                    break
                items += more[1]
            for s in items:
                founded = s.get("datumVzniku")
                if not founded or date.fromisoformat(founded[:10]) < since or s.get("datumZaniku"):
                    continue
                found[s["ico"]] = {
                    "ico": s["ico"],
                    "nazev": s.get("obchodniJmeno", ""),
                    "vznik": founded[:10],
                    "obec": (s.get("sidlo") or {}).get("nazevObce", ""),
                    "adresa": (s.get("sidlo") or {}).get("textovaAdresa", ""),
                    "nace": s.get("czNace") or [],
                    "zdroj": f"https://ares.gov.cz/ekonomicke-subjekty?ico={s['ico']}",
                }
    return sorted(found.values(), key=lambda x: x["vznik"], reverse=True), notes
