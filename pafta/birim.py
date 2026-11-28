import math
import statistics
from dataclasses import dataclass
from pafta.hata import Bulgu
from pafta.geometri import dikdortgen_kenar_olculeri
from pafta.kolon import _hatch_kolon_olculeri, _insert_etkin_katman

CM_KARSILIGI = {"mm": 0.1, "cm": 1.0, "m": 100.0}
BASLIK = {4: "mm", 5: "cm", 6: "m"}
INSUNITS_ADLARI = {1: "inch", 2: "feet", 3: "miles", 4: "mm", 5: "cm", 6: "m", 7: "km"}
DESTEKLENEN_INSUNITS = frozenset(BASLIK)
_FIZIKSEL_BIRIM_CM = CM_KARSILIGI


@dataclass(frozen=True)
class OlcekModeli:
    """Map raw WCS drawing coordinates to one explicitly selected physical unit.

    ``ham_birim_per_birim`` is the number of raw drawing units per one
    ``birim`` (mm, cm, or m). It is a scale, not an inferred unit decision.
    """

    birim: str
    ham_birim_per_birim: float = 1.0
    kaynak: str = "STANDART_BIRIM"

    def __post_init__(self):
        if self.birim not in _FIZIKSEL_BIRIM_CM:
            raise ValueError(f"Desteklenmeyen fiziksel birim: {self.birim}")
        try:
            factor = float(self.ham_birim_per_birim)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Ölçek katsayısı sonlu ve pozitif olmalıdır") from exc
        if not math.isfinite(factor) or factor <= 0:
            raise ValueError("Ölçek katsayısı sonlu ve pozitif olmalıdır")
        raw_per_cm = factor / _FIZIKSEL_BIRIM_CM[self.birim]
        area_per_unit = factor * factor
        area_per_cm = raw_per_cm * raw_per_cm
        if (not math.isfinite(raw_per_cm) or raw_per_cm <= 0
                or not math.isfinite(area_per_unit) or area_per_unit <= 0
                or not math.isfinite(area_per_cm) or area_per_cm <= 0):
            raise ValueError("Ölçek katsayısı analiz aralığında temsil edilebilir olmalıdır")
        object.__setattr__(self, "ham_birim_per_birim", factor)

    @classmethod
    def standart(cls, birim: str) -> "OlcekModeli":
        """Use the legacy convention: one raw coordinate unit equals the unit."""
        return cls(birim=birim)

    @classmethod
    def acik_kalibrasyon(cls, birim: str, ham_birim_per_birim: float) -> "OlcekModeli":
        """Create an explicit caller-supplied calibration; never auto-inferred."""
        return cls(birim, ham_birim_per_birim, "ACIK_KULLANICI_KALIBRASYONU")

    @property
    def ham_birim_per_cm(self) -> float:
        return self.ham_birim_per_birim / _FIZIKSEL_BIRIM_CM[self.birim]

    def uzunluk_hamdan_fiziksele(self, value: float, hedef_birim: str | None = None) -> float:
        target = hedef_birim or self.birim
        return self._convert(value, target, squared=False)

    def uzunluk_fizikseldan_hama(self, value: float, kaynak_birim: str | None = None) -> float:
        source = kaynak_birim or self.birim
        self._validate_unit(source)
        number = self._finite_value(value)
        result = number * (_FIZIKSEL_BIRIM_CM[source] / _FIZIKSEL_BIRIM_CM[self.birim]) * self.ham_birim_per_birim
        return self._finite_result(result)

    def alan_hamdan_fiziksele(self, value: float, hedef_birim: str | None = None) -> float:
        return self._convert(value, hedef_birim or self.birim, squared=True)

    def alan_fizikseldan_hama(self, value: float, kaynak_birim: str | None = None) -> float:
        source = kaynak_birim or self.birim
        self._validate_unit(source)
        number = self._finite_value(value)
        unit_ratio = _FIZIKSEL_BIRIM_CM[source] / _FIZIKSEL_BIRIM_CM[self.birim]
        result = number * unit_ratio**2 * self.ham_birim_per_birim**2
        return self._finite_result(result)

    @staticmethod
    def oran_boyutsuz(value: float) -> float:
        """Ratios have no length scale and are returned unchanged."""
        return float(value)

    def _convert(self, value: float, target: str, squared: bool) -> float:
        self._validate_unit(target)
        number = self._finite_value(value)
        divisor = self.ham_birim_per_birim**2 if squared else self.ham_birim_per_birim
        if not math.isfinite(divisor) or divisor <= 0:
            raise ValueError("Ölçek dönüşümü temsil edilebilir aralığın dışında")
        unit_ratio = _FIZIKSEL_BIRIM_CM[self.birim] / _FIZIKSEL_BIRIM_CM[target]
        if squared:
            unit_ratio **= 2
        return self._finite_result(number / divisor * unit_ratio)

    @staticmethod
    def _validate_unit(unit: str) -> None:
        if unit not in _FIZIKSEL_BIRIM_CM:
            raise ValueError(f"Desteklenmeyen fiziksel birim: {unit}")

    @staticmethod
    def _finite_value(value: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Dönüştürülen değer sonlu sayı olmalıdır") from exc
        if not math.isfinite(number):
            raise ValueError("Dönüştürülen değer sonlu sayı olmalıdır")
        return number

    @staticmethod
    def _finite_result(value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Dönüşüm sonucu sonlu sayı olmalıdır")
        return value


# Public compatibility map: standard raw drawing units per centimetre.
CARPAN = {unit: 1.0 / cm_per_unit for unit, cm_per_unit in CM_KARSILIGI.items()}

KISA_KENAR_CM = (15.0, 120.0)
MIN_ORNEK = 5


class BirimBelirsizHatasi(ValueError):
    """Çizim birimi belirlenemediği için ölçüye duyarlı analizi durdurur."""


@dataclass
class BirimSonuc:
    birim: str | None
    baslik: str | None
    medyan: float | None
    adet: int
    bulgular: list
    fiziksel_gozlem_adedi: int = 0
    bagimsiz_kaynak_adedi: int = 0
    geometrik_birim_adayi: str | None = None


@dataclass(frozen=True)
class _BirimKaniti:
    olcu: float
    tur: str
    geometri: tuple
    kaynak: str


@dataclass(frozen=True)
class Ayar:
    """Analysis thresholds expressed in raw WCS drawing-coordinate lengths.

    ``olcek_modeli`` maps physical threshold values into those raw units.
    Geometry result coordinates and lengths remain raw; callers must use the
    scale model conversion methods before presenting custom-scale lengths as
    physical measurements.
    """

    birim: str
    tol_uc: float
    tol_aks: float
    kiris_en_min: float
    kiris_en_max: float
    yuz_max: float
    tol_eksen: float
    kolon_min_dikdortgen: float = 30.0
    kolon_min_dairesel: float = 35.0
    perde_min_kalinlik: float = 25.0
    perde_min_oran: float = 6.0
    olcek_modeli: OlcekModeli | None = None

    @staticmethod
    def olustur(birim, olcek_modeli=None):
        if birim not in CARPAN:
            raise ValueError(f"Birim belirsiz: {birim}")
        olcek = olcek_modeli or OlcekModeli.standart(birim)
        if not isinstance(olcek, OlcekModeli):
            raise ValueError("olcek_modeli bir OlcekModeli olmalıdır")
        if olcek.birim != birim:
            raise ValueError("Ayar birimi ile ölçek modelinin fiziksel birimi aynı olmalıdır")
        c = olcek.ham_birim_per_cm
        values = (1*c, 5*c, 10*c, 80*c, 60*c, 10*c,
                  30.0*c, 35.0*c, 25.0*c, 6.0)
        if not all(math.isfinite(value) for value in values) or not all(value > 0 for value in values[:9]):
            raise ValueError("Ölçek katsayısı analiz eşiklerinde temsil edilebilir olmalıdır")
        return Ayar(
            birim, *values, olcek
        )


def kisa_kenarlar(msp, katmanlar=None):
    kat = {k.upper() for k in katmanlar} if katmanlar else None
    sonuc = []

    for e in msp.query("LWPOLYLINE"):
        pts = [(p[0], p[1]) for p in e.get_points("xy")]
        if len(pts) < 3:
            continue
        if kat is not None and e.dxf.layer.upper() not in kat:
            continue

        # Kapalı polyline veya uçları birbirine çok yakın (kapanabilir) kolon adayı
        if not e.closed:
            d_uc = math.dist(pts[0], pts[-1])
            # Uçları açık ama çizgiye göre çok yakınsa kolon kabul et
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            kisa = min(max(xs)-min(xs), max(ys)-min(ys))
            if kisa == 0 or d_uc > kisa * 0.2:
                continue
        else:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            kisa = min(max(xs)-min(xs), max(ys)-min(ys))

        if kisa > 0:
            sonuc.append(kisa)

    return sonuc


def _ayni_fiziksel_geometri(a, b):
    if a.tur != b.tur or len(a.geometri) != len(b.geometri):
        return False
    tol = max(a.olcu, b.olcu) * 1e-8 + 1e-10
    return all(any(math.dist(p, q) <= tol for q in b.geometri) for p in a.geometri) and all(
        any(math.dist(q, p) <= tol for p in a.geometri) for q in b.geometri
    )


def _birim_kanitlari(msp, katmanlar=None):
    """Her geçerli ölçümü konumu ve bilinebilen kaynak türüyle topla."""
    kat = {k.upper() for k in katmanlar} if katmanlar else None
    kanitlar = []
    for e in msp.query("LWPOLYLINE"):
        if kat is not None and e.dxf.layer.upper() not in kat:
            continue
        olculer = dikdortgen_kenar_olculeri(e)
        if olculer is None or e.dxf.get("extrusion", (0, 0, 1)) != (0, 0, 1):
            continue
        pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        if len(pts) == 5 and math.dist(pts[0], pts[-1]) <= max(olculer) * 1e-12:
            pts.pop()
        if len(pts) == 4 and all(math.isfinite(c) for p in pts for c in p):
            kanitlar.append(_BirimKaniti(olculer[0], "rect", tuple(pts), "model"))
    for circle in msp.query("CIRCLE"):
        if kat is not None and circle.dxf.layer.upper() not in kat:
            continue
        radius = float(circle.dxf.radius)
        center = circle.dxf.center
        if (math.isfinite(radius) and radius > 0 and math.isfinite(center.x)
                and math.isfinite(center.y)
                and circle.dxf.get("extrusion", (0, 0, 1)) == (0, 0, 1)):
            kanitlar.append(_BirimKaniti(2.0 * radius, "circle",
                ((center.x, center.y), (center.x + radius, center.y)), "model"))
    for ins in msp.query("INSERT"):
        xs = ins.dxf.get("xscale", 1.0)
        ys = ins.dxf.get("yscale", 1.0)
        if not all(math.isfinite(v) and abs(v) >= 1e-6 for v in (xs, ys)):
            continue
        block = msp.doc.blocks.get(ins.dxf.name)
        if block is None:
            continue
        for yerlesim in ins.multi_insert() if ins.mcount > 1 else (ins,):
            matrix = yerlesim.matrix44()
            for hatch in block.query("HATCH"):
                if kat is not None and _insert_etkin_katman(hatch, ins).upper() not in kat:
                    continue
                olcu = _hatch_kolon_olculeri(hatch, matrix)
                if olcu is not None and math.isfinite(olcu[1][0]) and olcu[1][0] > 0:
                    kanitlar.append(_BirimKaniti(olcu[1][0], "rect", tuple(olcu[0]), "insert"))
    return kanitlar


def _kanit_sayilari(kanitlar):
    # Model geometrileri ayrı çizilmiş kaynaklar olarak ele alınır. Aynı
    # fiziksel sınır farklı türlerde tekrar edilirse bir kez sayılır.
    fiziksel = []
    for k in kanitlar:
        if not any(_ayni_fiziksel_geometri(k, g[0]) for g in fiziksel):
            fiziksel.append([k, set()])
        grup = next(g for g in fiziksel if _ayni_fiziksel_geometri(k, g[0]))
        grup[1].add(k.kaynak)
    model = sum("model" in kaynaklar for _, kaynaklar in fiziksel)
    # Farklı INSERT bloklarının oluşturulma geçmişi bilinmediği için onların
    # birbirinden bağımsız olduğunu varsaymak güvenli değildir.
    insert_var = any("insert" in kaynaklar for _, kaynaklar in fiziksel)
    return len(fiziksel), model if model else int(insert_var)


def _geometrik_aday(deger):
    uygun = [
        birim for birim, carpan in CM_KARSILIGI.items()
        if KISA_KENAR_CM[0] <= deger * carpan <= KISA_KENAR_CM[1]
    ]
    return uygun[0] if len(uygun) == 1 else None


def _belirsiz_sonuc(
    baslik, medyan, adet, bulgular, mesaj, kod="BIRIM_BELIRSIZ",
    fiziksel=0, bagimsiz=0, geometrik_birim_adayi=None,
):
    if baslik:
        mesaj = f"DXF başlığında {baslik} birimi var; {mesaj}"
    else:
        mesaj = f"DXF birim başlığı bilinmiyor; {mesaj}"
    mesaj += ". Güvenli analiz için kullanıcı birimi açıkça seçmeli."
    bulgular.append(Bulgu(kod, "HATA", mesaj))
    return BirimSonuc(
        None, baslik, medyan, adet, bulgular, fiziksel, bagimsiz,
        geometrik_birim_adayi,
    )


def _insunits_kodu(doc):
    """Read the raw header code without treating unsupported values as unset."""
    raw = doc.header.get("$INSUNITS", 0)
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        return None


def birim_tahmin(doc, katmanlar=None):
    kod = _insunits_kodu(doc)
    baslik = INSUNITS_ADLARI.get(kod)
    kanitlar = _birim_kanitlari(doc.modelspace(), katmanlar)
    kisa = [k.olcu for k in kanitlar]
    dikdortgen_adedi = sum(k.tur == "rect" for k in kanitlar)
    fiziksel_adet, bagimsiz_adet = _kanit_sayilari(kanitlar)
    bulgular = []

    if kod not in (None, 0, *DESTEKLENEN_INSUNITS):
        return _belirsiz_sonuc(
            baslik, statistics.median(kisa) if kisa else None, len(kisa), bulgular,
            f"DXF $INSUNITS={kod} desteklenmiyor; geometri mm/cm/m birimine çevrilerek yorumlanmadı",
            kod="BIRIM_BASLIK_DESTEKLENMIYOR", fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    if not kisa:
        return _belirsiz_sonuc(
            baslik, None, 0, bulgular,
            "doğrulanmış dikdörtgen veya daire çapı örneği yok", fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    med = statistics.median(kisa)
    if bagimsiz_adet < MIN_ORNEK or dikdortgen_adedi == 0:
        return _belirsiz_sonuc(
            baslik, med, len(kisa), bulgular,
            f"Yalnızca {bagimsiz_adet} geometrik örnek var (en az {MIN_ORNEK} bağımsız kaynak ve bir doğrulanmış dikdörtgen gerekli)",
            fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    adaylar = [_geometrik_aday(deger) for deger in kisa]
    bulunanlar = {aday for aday in adaylar if aday is not None}
    if len(bulunanlar) > 1:
        return _belirsiz_sonuc(
            baslik, med, len(kisa), bulgular,
            "doğrulanmış geometrik ölçüler farklı birim aralıklarına düşüyor; otomatik seçim yapılmadı",
            kod="BIRIM_GEO_TUTARSIZ", fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    if not bulunanlar:
        return _belirsiz_sonuc(
            baslik, med, len(kisa), bulgular,
            f"doğrulanmış geometrik ölçüler güvenilir aralığa uymuyor (medyan {med:.2f})", fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    birim = next(iter(bulunanlar))
    if any(aday is None for aday in adaylar):
        return _belirsiz_sonuc(
            baslik, med, len(kisa), bulgular,
            "geometrik ölçüler tutarlı bir birim aralığını desteklemiyor; otomatik seçim yapılmadı",
            kod="BIRIM_GEO_TUTARSIZ", fiziksel=fiziksel_adet, bagimsiz=bagimsiz_adet,
        )

    if baslik and baslik != birim:
        return _belirsiz_sonuc(
            baslik, med, len(kisa), bulgular,
            f"yeterli geometri {birim} birimini destekliyor; başlıkla çelişki otomatik çözülemedi",
            kod="BIRIM_BASLIK_UYUSMUYOR", fiziksel=fiziksel_adet,
            bagimsiz=bagimsiz_adet, geometrik_birim_adayi=birim,
        )

    return BirimSonuc(
        birim, baslik, med, len(kisa), bulgular, fiziksel_adet,
        bagimsiz_adet, geometrik_birim_adayi=birim,
    )
