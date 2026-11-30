"""ELI-67: PLZ → Bundesland, the helper behind the Manager filter "Bundesland".

The two-digit Leitregion is not enough: Aschaffenburg (637xx) sits in a
Hessian 6x block, Wertheim (97877) is a Baden-Württemberg island inside
Bavarian 97xxx, Altenburg (046xx) is Thuringia inside Saxon 04xxx. The cases
below are those boundaries — each one a place a Leitregion map gets wrong.
"""

from __future__ import annotations

import pytest

from app.domain.common import bundesland


@pytest.mark.parametrize(
    ("plz", "land"),
    [
        ("80331", "BY"),  # München
        ("10115", "BE"),  # Berlin-Mitte
        ("20095", "HH"),  # Hamburg
        ("28195", "HB"),  # Bremen
        ("27568", "HB"),  # Bremerhaven — far from Bremen's 28xxx
        ("01067", "SN"),  # Dresden, the first range
        ("99998", "TH"),  # the last range
        # Islands inside a neighbour's Leitregion:
        ("63739", "BY"),  # Aschaffenburg in the Hessian 6x block
        ("63065", "HE"),  # Offenbach, same Leitregion 63
        ("97877", "BW"),  # Wertheim in Bavarian 97xxx
        ("97892", "BY"),  # Kreuzwertheim, across the Main
        ("97070", "BY"),  # Würzburg
        ("04600", "TH"),  # Altenburg in Saxon 04xxx
        ("04109", "SN"),  # Leipzig
        ("12529", "BB"),  # Schönefeld between Berlin ranges
        ("12527", "BE"),  # Berlin-Grünau, next door
        ("27498", "SH"),  # Helgoland
        ("27499", "HH"),  # Neuwerk — Hamburg's island
        ("88131", "BY"),  # Lindau (Bodensee), inside Baden-Württemberg's 88xxx
        ("88045", "BW"),  # Friedrichshafen
        ("89231", "BY"),  # Neu-Ulm
        ("89073", "BW"),  # Ulm, across the Danube
        ("68519", "HE"),  # Viernheim among Mannheim's 68xxx
        ("68159", "BW"),  # Mannheim
        ("55246", "HE"),  # Mainz-Kostheim, Hessian although "Mainz"
        ("55116", "RP"),  # Mainz
        ("96515", "TH"),  # Sonneberg among Bavarian 96xxx
        ("96450", "BY"),  # Coburg
        ("36404", "TH"),  # Vacha, after Hessian 36xxx
        ("36037", "HE"),  # Fulda
        ("66482", "RP"),  # Zweibrücken between Saarland ranges
        ("66111", "SL"),  # Saarbrücken
        ("19309", "BB"),  # Lenzen, inside Mecklenburg's 19xxx
        ("19053", "MV"),  # Schwerin
        ("23923", "MV"),  # Schönberg, after Schleswig-Holstein's 23xxx
        ("23552", "SH"),  # Lübeck
        ("21465", "SH"),  # Reinbek, between Hamburg and Lower Saxony
        ("21073", "HH"),  # Hamburg-Harburg
        ("38820", "ST"),  # Halberstadt
        ("38100", "NI"),  # Braunschweig
        ("06108", "ST"),  # Halle (Saale)
        ("65558", "RP"),  # Burgschwalbach in Hessian 65xxx
        ("65549", "HE"),  # Limburg
    ],
)
def test_a_postcode_lands_in_its_state(plz: str, land: str) -> None:
    assert bundesland.land_for_plz(plz) == land


@pytest.mark.parametrize(
    "plz",
    [
        "21039",  # Hamburg-Bergedorf AND Börnsen (Schleswig-Holstein)
        "22145",  # Hamburg-Farmsen AND Braak (Schleswig-Holstein)
        "07919",  # Pausa-Mühltroff (SN) AND Kirschkau (TH)
        "69434",  # Hirschhorn (HE) AND Brombach (BW)
        "59969",  # Hallenberg (NW) AND Bromskirchen (HE)
        "65391",  # Lorch (HE) AND Sauerthal (RP)
    ],
)
def test_a_postcode_spanning_two_states_is_not_guessed(plz: str) -> None:
    assert bundesland.land_for_plz(plz) is None


@pytest.mark.parametrize(
    "raw",
    [None, "", "   ", "8033", "803311", "8033a", "D-80331", "1010", "8001", "abcde", "00000", "00999"],
)
def test_anything_but_a_known_five_digit_code_has_no_state(raw) -> None:
    assert bundesland.land_for_plz(raw) is None


def test_surrounding_whitespace_is_ignored() -> None:
    assert bundesland.land_for_plz(" 80331 ") == "BY"


@pytest.mark.parametrize("country", [None, "", "DE", "Deutschland", "germany", " D "])
def test_a_german_or_unstated_country_reads_the_postcode(country) -> None:
    assert bundesland.land_for_plz("80331", country) == "BY"


@pytest.mark.parametrize("country", ["AT", "Österreich", "Austria", "CH", "Schweiz", "Frankreich"])
def test_a_foreign_country_is_never_a_german_state(country) -> None:
    """An Austrian 4-digit code is not padded into Germany, and a five-digit
    code abroad (France) is not read as German either."""
    assert bundesland.land_for_plz("80331", country) is None


@pytest.mark.parametrize(
    ("country", "code"),
    [("AT", "AT"), ("Österreich", "AT"), ("austria", "AT"), ("CH", "CH"), ("Schweiz", "CH"),
     ("Switzerland", "CH"), ("DE", "DE"), ("Deutschland", "DE"), (None, None), ("", None), ("Frankreich", "?")],
)
def test_country_codes(country, code) -> None:
    assert bundesland.country_code(country) == code


@pytest.mark.parametrize(
    ("text", "plz"),
    [("80331 München", "80331"), ("München, 80331", "80331"), ("Hauptstr. 5, D-10115 Berlin", "10115"),
     ("Berlin", None), (None, None), ("Tel 0891234567", None), ("1010 Wien", None)],
)
def test_a_postcode_is_read_from_a_free_text_location(text, plz) -> None:
    assert bundesland.first_plz(text) == plz


def test_the_ranges_are_ordered_and_disjoint() -> None:
    previous = "00000"
    for lo, hi, land in bundesland.PLZ_RANGES:
        assert len(lo) == len(hi) == 5 and lo <= hi
        assert lo > previous, (lo, previous)
        assert land in bundesland.LAENDER
        previous = hi


def test_every_state_has_a_range() -> None:
    assert {land for _, _, land in bundesland.PLZ_RANGES} == set(bundesland.LAENDER)
