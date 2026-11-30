"""German postcode (PLZ) → Bundesland, deterministic and static (ELI-67).

The Manager list filters by Bundesland. Neither `companies` nor `managers`
stores a state, only a postcode, so the state is derived here — by a table,
never by a model, and never by guessing.

Why ranges and not the two-digit Leitregion: a Leitregion is not a state.
Aschaffenburg (637xx) is Bavarian inside a Hessian 6x block, Wertheim (97877)
is Baden-Württemberg inside Bavarian 97xxx, Altenburg (046xx) is Thuringia
inside Saxon 04xxx, Lindau (881xx) is Bavarian inside 88xxx. `tests/
test_bundesland.py` pins those boundaries.

**Source.** GeoNames postal-code dump for Germany,
https://download.geonames.org/export/zip/DE.zip (fetched 2026-11-30, DE.txt
sha256 55154557652e876d519482ac570bd39c3c08a892d641cc31b6716c30b1932a62),
licensed CC BY 4.0 — attribution: "Postal code data © GeoNames
(www.geonames.org), CC BY 4.0". Derived as follows, so it can be redone:

1. only place rows (the `accuracy` column set) — GeoNames also lists
   Großkunden-PLZ under the company's HEAD-OFFICE state (Fressnapf's 04160
   Leipzig code is filed under Nordrhein-Westfalen), which would punch false
   islands into the table;
2. a PLZ whose places lie in two states is left OUT (the ten below) — a
   border postcode is not guessed; it simply matches no state;
3. consecutive PLZs of one state are merged into a range from the first to
   the last known code. A code that is not in the source (a gap between two
   ranges) matches no state.

Cross-border PLZs left out: 07919, 14715, 17337, 19273, 19357, 21039, 22145,
59969, 65391, 69434.

Austria and Switzerland are NOT read from the postcode — their four-digit
codes overlap nothing German but a padded or mistyped one could — they are
recognised from the `country` field (`country_code`).
"""

from __future__ import annotations

import bisect
import re

from sqlalchemy import and_, func, or_
from sqlalchemy.sql.elements import ColumnElement

#: The sixteen states, by their ISO 3166-2:DE suffix.
LAENDER: dict[str, str] = {
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}

#: Countries the filter offers besides the German states, recognised only by
#: the `country` field.
COUNTRIES: dict[str, str] = {"AT": "Österreich", "CH": "Schweiz"}

#: How each country is spelled in the record. Lower-cased; the SQLite lower()
#: leaves non-ASCII letters alone, so "Österreich" is listed in both cases.
COUNTRY_SPELLINGS: dict[str, tuple[str, ...]] = {
    "DE": ("de", "deu", "d", "ger", "germany", "deutschland", "bundesrepublik deutschland"),
    "AT": ("at", "aut", "a", "austria", "österreich", "Österreich", "oesterreich"),
    "CH": ("ch", "che", "switzerland", "schweiz", "suisse", "svizzera"),
}

#: (first PLZ, last PLZ, state), ordered and disjoint. Generated — see above.
PLZ_RANGES: tuple[tuple[str, str, str], ...] = (
    ("01067", "01936", "SN"),
    ("01945", "01998", "BB"),
    ("02625", "02999", "SN"),
    ("03042", "03253", "BB"),
    ("04103", "04579", "SN"),
    ("04600", "04639", "TH"),
    ("04643", "04889", "SN"),
    ("04895", "04936", "BB"),
    ("06108", "06547", "ST"),
    ("06556", "06578", "TH"),
    ("06618", "06926", "ST"),
    ("07318", "07907", "TH"),
    ("07922", "07950", "TH"),
    ("07952", "07952", "SN"),
    ("07955", "07980", "TH"),
    ("07985", "07985", "SN"),
    ("07987", "07989", "TH"),
    ("08056", "09661", "SN"),
    ("10115", "12527", "BE"),
    ("12529", "12529", "BB"),
    ("12555", "14199", "BE"),
    ("14469", "14712", "BB"),
    ("14727", "16949", "BB"),
    ("17033", "17259", "MV"),
    ("17268", "17291", "BB"),
    ("17309", "17322", "MV"),
    ("17326", "17326", "BB"),
    ("17328", "17335", "MV"),
    ("17348", "19260", "MV"),
    ("19288", "19306", "MV"),
    ("19309", "19348", "BB"),
    ("19370", "19417", "MV"),
    ("20038", "21037", "HH"),
    ("21073", "21149", "HH"),
    ("21217", "21449", "NI"),
    ("21465", "21521", "SH"),
    ("21522", "21522", "NI"),
    ("21524", "21529", "SH"),
    ("21614", "21789", "NI"),
    ("22041", "22111", "HH"),
    ("22113", "22113", "SH"),
    ("22115", "22143", "HH"),
    ("22147", "22769", "HH"),
    ("22844", "23919", "SH"),
    ("23923", "23999", "MV"),
    ("24103", "25999", "SH"),
    ("26121", "27478", "NI"),
    ("27498", "27498", "SH"),
    ("27499", "27499", "HH"),
    ("27568", "27580", "HB"),
    ("27607", "27809", "NI"),
    ("28195", "28779", "HB"),
    ("28790", "29399", "NI"),
    ("29410", "29416", "ST"),
    ("29439", "31868", "NI"),
    ("32049", "33829", "NW"),
    ("34117", "34329", "HE"),
    ("34346", "34355", "NI"),
    ("34359", "34396", "HE"),
    ("34414", "34439", "NW"),
    ("34454", "36399", "HE"),
    ("36404", "36469", "TH"),
    ("37073", "37199", "NI"),
    ("37213", "37299", "HE"),
    ("37308", "37359", "TH"),
    ("37412", "37649", "NI"),
    ("37671", "37688", "NW"),
    ("37691", "37691", "NI"),
    ("37696", "37696", "NW"),
    ("37697", "38479", "NI"),
    ("38486", "38489", "ST"),
    ("38518", "38729", "NI"),
    ("38820", "39649", "ST"),
    ("40210", "48432", "NW"),
    ("48455", "48465", "NI"),
    ("48477", "48477", "NW"),
    ("48480", "48480", "NI"),
    ("48485", "48485", "NW"),
    ("48488", "48488", "NI"),
    ("48493", "48496", "NW"),
    ("48499", "48531", "NI"),
    ("48565", "48739", "NW"),
    ("49074", "49459", "NI"),
    ("49477", "49549", "NW"),
    ("49565", "49849", "NI"),
    ("50126", "51597", "NW"),
    ("51598", "51598", "RP"),
    ("51643", "53359", "NW"),
    ("53424", "53579", "RP"),
    ("53604", "53604", "NW"),
    ("53619", "53619", "RP"),
    ("53639", "53949", "NW"),
    ("54290", "55239", "RP"),
    ("55246", "55252", "HE"),
    ("55257", "56869", "RP"),
    ("57072", "57489", "NW"),
    ("57518", "57648", "RP"),
    ("58089", "59964", "NW"),
    ("60306", "63699", "HE"),
    ("63739", "63939", "BY"),
    ("64283", "65388", "HE"),
    ("65396", "65556", "HE"),
    ("65558", "65582", "RP"),
    ("65589", "65620", "HE"),
    ("65623", "65626", "RP"),
    ("65627", "65627", "HE"),
    ("65629", "65629", "RP"),
    ("65719", "65936", "HE"),
    ("66111", "66459", "SL"),
    ("66482", "66509", "RP"),
    ("66557", "66839", "SL"),
    ("66849", "67829", "RP"),
    ("68159", "68239", "BW"),
    ("68519", "68519", "HE"),
    ("68526", "68549", "BW"),
    ("68623", "68649", "HE"),
    ("68723", "69234", "BW"),
    ("69239", "69239", "HE"),
    ("69242", "69429", "BW"),
    ("69436", "69469", "BW"),
    ("69483", "69488", "HE"),
    ("69493", "69502", "BW"),
    ("69509", "69509", "HE"),
    ("69514", "69514", "BW"),
    ("69517", "69518", "HE"),
    ("70173", "76709", "BW"),
    ("76726", "76891", "RP"),
    ("77652", "79879", "BW"),
    ("80331", "87789", "BY"),
    ("88045", "88099", "BW"),
    ("88131", "88145", "BY"),
    ("88147", "88147", "BW"),
    ("88149", "88179", "BY"),
    ("88212", "89198", "BW"),
    ("89231", "89449", "BY"),
    ("89518", "89619", "BW"),
    ("90402", "96489", "BY"),
    ("96515", "96528", "TH"),
    ("97070", "97859", "BY"),
    ("97877", "97877", "BW"),
    ("97892", "97892", "BY"),
    ("97896", "97900", "BW"),
    ("97901", "97909", "BY"),
    ("97922", "97999", "BW"),
    ("98527", "99998", "TH"),
)

_STARTS = [lo for lo, _, _ in PLZ_RANGES]
_PLZ = re.compile(r"^\d{5}$")
_PLZ_IN_TEXT = re.compile(r"(?<!\d)\d{5}(?!\d)")


def country_code(country: str | None) -> str | None:
    """"DE", "AT" or "CH" for a recognised spelling; None when unstated;
    "?" for any other country — which is never a German state."""
    key = (country or "").strip()
    if not key:
        return None
    for code, spellings in COUNTRY_SPELLINGS.items():
        if key in spellings or key.lower() in spellings:
            return code
    return "?"


def land_for_plz(plz: str | None, country: str | None = None) -> str | None:
    """The state a German postcode lies in, or None.

    None for: no code, anything but exactly five digits after trimming
    ("D-80331" included — the record stores the code, not an address line),
    a code in no range, a cross-border code, and any country other than
    Germany or unstated."""
    if country_code(country) not in (None, "DE"):
        return None
    code = (plz or "").strip()
    if not _PLZ.match(code):
        return None
    i = bisect.bisect_right(_STARTS, code) - 1
    if i < 0:
        return None
    lo, hi, land = PLZ_RANGES[i]
    return land if lo <= code <= hi else None


def first_plz(text: str | None) -> str | None:
    """The first five-digit group in a free-text location ("80331 München",
    "Hauptstr. 5, D-10115 Berlin"). A longer digit run (a phone number) is
    not a postcode."""
    found = _PLZ_IN_TEXT.search(text or "")
    return found.group(0) if found else None


def is_plz(column) -> ColumnElement[bool]:
    """SQL: the trimmed column is exactly five digits. Portable — SQLite has
    no regex operator, so each character is range-checked."""
    code = func.trim(column)
    return and_(
        func.length(code) == 5,
        *(func.substr(code, i, 1).between("0", "9") for i in range(1, 6)),
    )


def plz_in_land(column, land: str) -> ColumnElement[bool]:
    """SQL twin of `land_for_plz(...) == land` for the code itself (the
    country is checked by the caller). Five equal-length digit strings
    compare like the numbers they spell, in any collation."""
    code = func.trim(column)
    return and_(
        is_plz(column),
        or_(*(code.between(lo, hi) for lo, hi, ln in PLZ_RANGES if ln == land)),
    )


def country_in(column, code: str) -> ColumnElement[bool]:
    """SQL: the country column spells `code` ("DE", "AT", "CH")."""
    spellings = COUNTRY_SPELLINGS[code]
    value = func.trim(column)
    return or_(value.in_(spellings), func.lower(value).in_(spellings))


def country_blank(column) -> ColumnElement[bool]:
    return func.length(func.trim(func.coalesce(column, ""))) == 0
