"""ELI-104: every candidate gets exactly ONE CV — the newest one.

The owner's rule: "I want the newest CV for each." A candidate in aiFind can
hold several CVs (an old one and an updated one) or a CV whose file name does
not say "CV". The CV that is labelled and read must be the newest; older ones
are kept as files, but not as the CV.
"""

from __future__ import annotations

from app.domain.atsimport.connectors.aifind import parse_attachments

HOST = "panam.apps.aifind.de"


def _att(i: int, name: str, created: str | None) -> dict:
    return {
        "id": f"a{i}",
        "name": name,
        "url": f"https://{HOST}/api/download/candidates/c1/{name}",
        "isCV": False,
        "isOriginalCV": False,
        "createdAt": created,
    }


def _kinds(values: list[dict]) -> dict[str, str]:
    return {d.filename: d.kind for d in parse_attachments(values, host=HOST)}


def test_only_the_newest_of_several_cvs_is_the_cv() -> None:
    kinds = _kinds([
        _att(1, "CV_Max_2023.pdf", "2023-03-01T10:00:00.000Z"),
        _att(2, "CV_Max_2026.pdf", "2026-01-15T10:00:00.000Z"),
        _att(3, "Lebenslauf_alt.docx", "2021-05-01T10:00:00.000Z"),
    ])
    assert kinds["CV_Max_2026.pdf"] == "cv"
    assert kinds["CV_Max_2023.pdf"] == "sonstiges"
    assert kinds["Lebenslauf_alt.docx"] == "sonstiges"


def test_epoch_millisecond_dates_are_ordered_too() -> None:
    kinds = _kinds([
        _att(1, "cv-new.pdf", "1767225600000"),  # 2026-01-01
        _att(2, "cv-old.pdf", "1609459200000"),  # 2021-01-01
    ])
    assert kinds == {"cv-new.pdf": "cv", "cv-old.pdf": "sonstiges"}


def test_without_a_cv_name_the_newest_readable_file_is_the_cv() -> None:
    kinds = _kinds([
        _att(1, "Max Mustermann.pdf", "2026-02-01T00:00:00Z"),
        _att(2, "Arbeitszeugnis.pdf", "2026-03-01T00:00:00Z"),
        _att(3, "Anschreiben.docx", "2025-01-01T00:00:00Z"),
        _att(4, "foto.jpg", "2026-04-01T00:00:00Z"),
    ])
    assert kinds["Max Mustermann.pdf"] == "cv"
    assert kinds["Arbeitszeugnis.pdf"] == "zeugnis"  # never promoted to CV
    assert kinds["Anschreiben.docx"] == "sonstiges"
    assert kinds["foto.jpg"] == "sonstiges"  # not a readable document


def test_a_named_cv_wins_over_a_newer_unnamed_file() -> None:
    kinds = _kinds([
        _att(1, "CV.pdf", "2025-01-01T00:00:00Z"),
        _att(2, "Gehaltsvorstellung.pdf", "2026-01-01T00:00:00Z"),
    ])
    assert kinds == {"CV.pdf": "cv", "Gehaltsvorstellung.pdf": "sonstiges"}


def test_missing_dates_keep_the_source_order_and_still_one_cv() -> None:
    docs = parse_attachments(
        [_att(1, "cv a.pdf", None), _att(2, "cv b.pdf", None)], host=HOST
    )
    assert [d.kind for d in docs].count("cv") == 1


def test_only_certificates_means_no_cv() -> None:
    kinds = _kinds([_att(1, "Zertifikat_AWS.pdf", "2026-01-01T00:00:00Z")])
    assert kinds == {"Zertifikat_AWS.pdf": "zertifikat"}
