"""Received invoices → import files for Czech accounting software (room "Přijaté faktury → účetnictví").

Input: invoices in the `invoice` schema (business_data.py), already validated by code. Output:
- POHODA XML (Stormware dataPack version 2, inv:invoice of type receivedInvoice; 21 % = priceHigh, 12 % =
  priceLow; optional předkontace and středisko),
- Money S3 XML (MoneyData / SeznamFaktPrij / FaktPrij; základní sazba = Zaklad22/DPH22, snížená = Zaklad5/DPH5 –
  Money's fixed element names regardless of the actual rate).
Formats follow the vendors' published XML import; verify with a test import in the client's program before the
first real use (the report says so).
"""

from typing import Any
from xml.sax.saxutils import escape


def _x(v: Any) -> str:
    return escape(str(v if v is not None else ""))


def _rates(inv: dict[str, Any]) -> dict[str, tuple[float, float]]:
    out = {"high": (0.0, 0.0), "low": (0.0, 0.0), "none": (0.0, 0.0)}
    for row in inv["radky_dph"]:
        key = "none" if row["sazba"] == 0 else "high" if row["sazba"] >= 20 else "low"
        base, vat = out[key]
        out[key] = (base + row["zaklad"], vat + row["dph"])
    return out


def _account(acc: str | None) -> tuple[str, str]:
    if acc and "/" in acc:
        number, bank = acc.split("/", 1)
        return number.strip(), bank.strip()
    return (acc or "").strip(), ""


def pohoda(invoices: list[dict[str, Any]], company_ico: str = "", predkontace: str = "", stredisko: str = "") -> str:
    items = []
    for i, inv in enumerate(invoices, 1):
        r = _rates(inv)
        d = inv["dodavatel"]
        number, bank = _account(d.get("ucet"))
        coding = f"<inv:accounting><typ:ids>{_x(predkontace)}</typ:ids></inv:accounting>" if predkontace else ""
        centre = f"<inv:centre><typ:ids>{_x(stredisko)}</typ:ids></inv:centre>" if stredisko else ""
        account = (
            (
                f"<inv:account><typ:accountNo>{_x(number)}</typ:accountNo><typ:bankCode>{_x(bank)}</typ:bankCode>"
                "</inv:account>"
            )
            if number
            else ""
        )
        items.append(
            f'<dat:dataPackItem id="{i}" version="2.0"><inv:invoice version="2.0"><inv:invoiceHeader>'
            "<inv:invoiceType>receivedInvoice</inv:invoiceType>"
            f"<inv:symVar>{_x(inv.get('vs') or '')}</inv:symVar>"
            f"<inv:originalDocument>{_x(inv['cislo'])}</inv:originalDocument>"
            f"<inv:date>{_x(inv['vystaveno'])}</inv:date>"
            f"<inv:dateTax>{_x(inv.get('duzp') or inv['vystaveno'])}</inv:dateTax>"
            f"<inv:dateAccounting>{_x(inv.get('duzp') or inv['vystaveno'])}</inv:dateAccounting>"
            f"<inv:dateDue>{_x(inv['splatnost'])}</inv:dateDue>{coding}"
            f"<inv:text>{_x(('Faktura ' + inv['cislo'] + ' – ' + d['nazev'])[:240])}</inv:text>"
            f"<inv:partnerIdentity><typ:address><typ:company>{_x(d['nazev'])}</typ:company>"
            f"<typ:ico>{_x(d['ico'])}</typ:ico><typ:dic>{_x(d.get('dic') or '')}</typ:dic></typ:address>"
            "</inv:partnerIdentity><inv:paymentType><typ:paymentType>draft</typ:paymentType></inv:paymentType>"
            f"{account}{centre}</inv:invoiceHeader><inv:invoiceSummary><inv:roundingDocument>none</inv:roundingDocument>"
            f"<inv:homeCurrency><typ:priceNone>{r['none'][0]:.2f}</typ:priceNone>"
            f"<typ:priceLow>{r['low'][0]:.2f}</typ:priceLow><typ:priceLowVAT>{r['low'][1]:.2f}</typ:priceLowVAT>"
            f"<typ:priceHigh>{r['high'][0]:.2f}</typ:priceHigh><typ:priceHighVAT>{r['high'][1]:.2f}</typ:priceHighVAT>"
            "</inv:homeCurrency></inv:invoiceSummary></inv:invoice></dat:dataPackItem>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<dat:dataPack id="prijate-faktury" ico="{_x(company_ico)}" application="AgentStudio" version="2.0" '
        'note="Import přijatých faktur" xmlns:dat="http://www.stormware.cz/schema/version_2/data.xsd" '
        'xmlns:inv="http://www.stormware.cz/schema/version_2/invoice.xsd" '
        'xmlns:typ="http://www.stormware.cz/schema/version_2/type.xsd">' + "".join(items) + "</dat:dataPack>\n"
    )


def money_s3(invoices: list[dict[str, Any]], predkontace: str = "", stredisko: str = "") -> str:
    items = []
    for inv in invoices:
        r = _rates(inv)
        d = inv["dodavatel"]
        total = sum(b + v for b, v in r.values())
        items.append(
            "<FaktPrij>"
            f"<Popis>{_x(('Faktura ' + inv['cislo'] + ' – ' + d['nazev'])[:50])}</Popis>"
            f"<PrijatDokl>{_x(inv['cislo'])}</PrijatDokl><VarSymbol>{_x(inv.get('vs') or '')}</VarSymbol>"
            f"<DatUcPr>{_x(inv.get('duzp') or inv['vystaveno'])}</DatUcPr><DatVyst>{_x(inv['vystaveno'])}</DatVyst>"
            f"<DatPln>{_x(inv.get('duzp') or inv['vystaveno'])}</DatPln><DatSplat>{_x(inv['splatnost'])}</DatSplat>"
            + (f"<PrKont>{_x(predkontace)}</PrKont>" if predkontace else "")
            + (f"<Stred>{_x(stredisko)}</Stred>" if stredisko else "")
            + f"<SouhrnDPH><Zaklad0>{r['none'][0]:.2f}</Zaklad0><Zaklad5>{r['low'][0]:.2f}</Zaklad5>"
            f"<Zaklad22>{r['high'][0]:.2f}</Zaklad22><DPH5>{r['low'][1]:.2f}</DPH5><DPH22>{r['high'][1]:.2f}</DPH22>"
            f"</SouhrnDPH><Celkem>{total:.2f}</Celkem>"
            f"<Adresa><ObchNazev>{_x(d['nazev'])}</ObchNazev><ICO>{_x(d['ico'])}</ICO>"
            f"<DIC>{_x(d.get('dic') or '')}</DIC>"
            "</Adresa></FaktPrij>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<MoneyData><SeznamFaktPrij>'
        + "".join(items)
        + "</SeznamFaktPrij></MoneyData>\n"
    )
