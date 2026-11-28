"""Explicit, user-supplied physical-scale calibration from WCS references.

This module deliberately does not inspect INSUNITS, DIMLFAC, dimension text, or
drawing geometry to infer a scale. Callers must supply measured physical spans.
"""

from dataclasses import dataclass
import math
from typing import Iterable

from pafta.birim import CM_KARSILIGI, OlcekModeli


@dataclass(frozen=True)
class KalibrasyonReferansi:
    """One stated physical distance between two raw WCS points.

    ``belirsizlik`` is an absolute physical-distance uncertainty in ``birim``.
    ``kaynak`` describes where the reference came from; it is not treated as
    independent identity unless ``referans_kimligi`` is also supplied.
    """

    nokta_a: tuple[float, ...]
    nokta_b: tuple[float, ...]
    fiziksel_mesafe: float
    birim: str
    kaynak: str
    belirsizlik: float | None = None
    referans_kimligi: str | None = None


@dataclass(frozen=True)
class KalibrasyonSonucu:
    durum: str
    birim: str
    olcek_modeli: OlcekModeli | None
    referanslar: tuple[KalibrasyonReferansi, ...]
    # Number of distinct WCS spans/explicit identities after deduplication.
    # This does not prove that the user's physical sources are independent.
    bagimsiz_referans_adedi: int
    tekrar_adedi: int
    katsayilar_ham_birim_per_birim: tuple[float, ...]
    tutarlilik_toleransi: float | None
    tolerans_gerekcesi: str


_SAYISAL_TOLERANS_GEREKCESI = (
    "Yalnız kayan nokta yuvarlaması: 8 koordinat ULP'si belirsizlik aralığının "
    "alt fiziksel mesafesine bölünür ve 8 katsayı ULP'si eklenir; çizim veya "
    "mühendislik toleransı değildir."
)


@dataclass(frozen=True)
class _OlculmusReferans:
    ref: KalibrasyonReferansi
    anahtar: tuple
    kimlik: str
    katsayi: float
    alt: float
    ust: float
    sayisal_tolerans: float


def kalibrasyon_hesapla(
    referanslar: Iterable[KalibrasyonReferansi],
    hedef_birim: str,
) -> KalibrasyonSonucu:
    """Calculate an explicit raw-units-per-physical-unit scale.

    One distinct WCS span yields ``TEK_REFERANS`` and a usable but
    unverified model. Two or more distinct, mutually consistent spans yield
    ``COKLU_REFERANS_TUTARLI``. Source independence is caller-provided and
    cannot be established by this geometry-only function. Invalid inputs raise ``ValueError``;
    insufficient, conflicting, or unrepresentable evidence returns no model.
    """

    if hedef_birim not in CM_KARSILIGI:
        raise ValueError(f"Desteklenmeyen hedef birim: {hedef_birim}")
    refs = tuple(referanslar)
    if any(not isinstance(ref, KalibrasyonReferansi) for ref in refs):
        raise ValueError("Tüm kayıtlar KalibrasyonReferansi olmalıdır")
    if not refs:
        return _sonuc("YETERSIZ_KANIT", hedef_birim, (), (), 0, 0, None)

    measured = tuple(_olc(ref, hedef_birim) for ref in refs)
    unique: list[_OlculmusReferans] = []
    seen_segments: dict[tuple, _OlculmusReferans] = {}
    seen_ids: dict[str, _OlculmusReferans] = {}
    duplicate_count = 0
    duplicate_conflict = False

    for item in measured:
        prior = seen_segments.get(item.anahtar)
        if prior is None and item.kimlik:
            prior = seen_ids.get(item.kimlik)
        if prior is None:
            seen_segments[item.anahtar] = item
            if item.kimlik:
                seen_ids[item.kimlik] = item
            unique.append(item)
            continue
        duplicate_count += 1
        allowance = max(prior.sayisal_tolerans, item.sayisal_tolerans)
        if max(prior.alt, item.alt) > min(prior.ust, item.ust) + allowance:
            duplicate_conflict = True
        # Register both aliases so a repeated ID with a new segment (or a
        # repeated segment with a new ID) cannot later re-enter as independent.
        seen_segments.setdefault(item.anahtar, prior)
        if item.kimlik:
            seen_ids.setdefault(item.kimlik, prior)

    coefficients = tuple(item.katsayi for item in measured)
    tolerance = max((item.sayisal_tolerans for item in unique), default=None)
    if duplicate_conflict:
        return _sonuc(
            "CELISKILI_REFERANS", hedef_birim, refs, coefficients,
            len(unique), duplicate_count, tolerance,
        )

    if not unique:
        return _sonuc("YETERSIZ_KANIT", hedef_birim, refs, coefficients, 0, duplicate_count, tolerance)

    lower = max(item.alt for item in unique)
    upper = min(item.ust for item in unique)
    tolerance = max(item.sayisal_tolerans for item in unique)
    if lower > upper + tolerance:
        return _sonuc(
            "CELISKILI_REFERANS", hedef_birim, refs, coefficients,
            len(unique), duplicate_count, tolerance,
        )

    if len(unique) == 1:
        coefficient = unique[0].katsayi
        status = "TEK_REFERANS"
    else:
        # The common uncertainty interval is the admissible scale range.
        # If it misses only by floating-point roundoff, its midpoint remains a
        # numerical reconciliation, never a physical tolerance relaxation.
        coefficient = lower + (upper - lower) / 2.0
        status = "COKLU_REFERANS_TUTARLI"

    try:
        model = OlcekModeli.acik_kalibrasyon(hedef_birim, coefficient)
    except (ValueError, OverflowError):
        return _sonuc(
            "OLCEK_TEMSIL_EDILEMIYOR", hedef_birim, refs, coefficients,
            len(unique), duplicate_count, tolerance,
        )
    return _sonuc(
        status, hedef_birim, refs, coefficients,
        len(unique), duplicate_count, tolerance, model,
    )


def _olc(ref: KalibrasyonReferansi, hedef_birim: str) -> _OlculmusReferans:
    if ref.birim not in CM_KARSILIGI:
        raise ValueError(f"Desteklenmeyen referans birimi: {ref.birim}")
    if not isinstance(ref.kaynak, str) or not ref.kaynak.strip():
        raise ValueError("Referans kaynağı boş olamaz")
    a = _nokta(ref.nokta_a)
    b = _nokta(ref.nokta_b)
    if len(a) != len(b):
        raise ValueError("WCS noktaları aynı boyutta olmalıdır")
    try:
        raw_distance = math.dist(a, b)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Ham WCS mesafesi hesaplanamadı") from exc
    if not math.isfinite(raw_distance) or raw_distance <= 0:
        raise ValueError("Ham WCS mesafesi sonlu ve sıfırdan büyük olmalıdır")

    physical = _sonlu(ref.fiziksel_mesafe, "Fiziksel mesafe")
    if physical <= 0:
        raise ValueError("Fiziksel mesafe sıfırdan büyük olmalıdır")
    uncertainty = 0.0 if ref.belirsizlik is None else _sonlu(ref.belirsizlik, "Belirsizlik")
    if uncertainty < 0 or uncertainty >= physical:
        raise ValueError("Belirsizlik negatif olamaz ve fiziksel mesafeden küçük olmalıdır")

    conversion = CM_KARSILIGI[ref.birim] / CM_KARSILIGI[hedef_birim]
    physical_target = physical * conversion
    uncertainty_target = uncertainty * conversion
    if not math.isfinite(physical_target) or physical_target <= 0:
        raise ValueError("Fiziksel mesafe hedef birimde temsil edilemiyor")
    coefficient = raw_distance / physical_target
    if not math.isfinite(coefficient) or coefficient <= 0:
        raise ValueError("Kalibrasyon katsayısı sonlu ve pozitif olmalıdır")

    low_distance = physical_target - uncertainty_target
    high_distance = physical_target + uncertainty_target
    if low_distance <= 0 or not math.isfinite(high_distance):
        raise ValueError("Belirsizlik aralığı geçersiz")
    lower = raw_distance / high_distance
    upper = raw_distance / low_distance
    coordinate_ulp = max(math.ulp(value) for value in (*a, *b))
    numerical_tolerance = 8.0 * coordinate_ulp / low_distance + 8.0 * math.ulp(coefficient)
    if not all(math.isfinite(value) for value in (lower, upper, numerical_tolerance)):
        raise ValueError("Kalibrasyon aralığı sonlu değil")

    endpoint_key = tuple(sorted((a, b)))
    identity = ref.referans_kimligi.strip() if isinstance(ref.referans_kimligi, str) else ""
    return _OlculmusReferans(ref, endpoint_key, identity, coefficient, lower, upper, numerical_tolerance)


def _nokta(value) -> tuple[float, ...]:
    if not isinstance(value, (tuple, list)) or len(value) not in (2, 3):
        raise ValueError("WCS noktası 2 veya 3 koordinat içermelidir")
    point = tuple(_sonlu(component, "WCS koordinatı") for component in value)
    return point


def _sonlu(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} sonlu sayı olmalıdır") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} sonlu sayı olmalıdır")
    return number


def _sonuc(durum, birim, refs, coefficients, independent, duplicates, tolerance, model=None):
    return KalibrasyonSonucu(
        durum=durum,
        birim=birim,
        olcek_modeli=model,
        referanslar=tuple(refs),
        bagimsiz_referans_adedi=independent,
        tekrar_adedi=duplicates,
        katsayilar_ham_birim_per_birim=tuple(coefficients),
        tutarlilik_toleransi=tolerance,
        tolerans_gerekcesi=_SAYISAL_TOLERANS_GEREKCESI,
    )
