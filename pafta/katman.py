from dataclasses import dataclass, field
import unicodedata

from pafta.hata import Bulgu
from pafta.isaret import (
    isaretli_mi,
    ISARET_AKS,
    ISARET_KIRIS_EKSEN,
    ISARET_PERDE_EKSEN,
    ISARET_HATA,
)


KATEGORILER = ("KOLON", "KIRIS", "AKS", "PERDE")

ESLESMELER = {
    "KOLON": ("KOLON", "SUTUN", "COLUMN", "COLUMNS", "COLUMNA", "STUP", "POTEAU"),
    "KIRIS": ("KIRIS", "BEAM", "BEAMS", "KIRISLER", "VIGA", "VIGAS", "GREDA", "GREDE", "POUTRE"),
    "AKS": ("AKS", "AXIS", "GRID", "GRIDS", "AXE", "AXES", "EJE", "EJES"),
    "PERDE": ("PERDE", "SHEARWALL", "SHEAR_WALL", "WALL", "ZID", "VOILE"),
}

TAM_ESLESME = {
    "KOLON": ("COL", "COLS"),
    "AKS": ("OSI",),
}

# Layer names are hints for selecting source geometry, not evidence that an
# entity is a physical structural member. These view/annotation suffixes are
# deliberately kept out of automatic geometry-layer selection.
GORUNUS_EKLERI = {
    "CORTE", "CORTES", "SECCION", "SECCIONES", "SECTION", "SECTIONS",
    "ELEVACION", "ELEVACIONES", "ELEVATION", "ELEVATIONS", "DETALLE",
    "DETALLES", "DETAIL", "DETAILS", "ARMADO", "ARMADURA", "REFUERZO",
    "ESTRIBO", "ESTRIBOS", "STIRRUP", "STIRRUPS",
    "GOR", "GORUNUS",
}
KIRIS_GRAFIK_EKLERI = {"LLENA", "LLENO", "HATCH", "FILL", "FILLED", "TARAMA"}
KOLON_GRAFIK_EKLERI = {"LLENA", "LLENO", "HATCH", "FILL", "FILLED", "TARAMA"}
AKS_ANOTASYON_EKLERI = {
    "SIMBOLO", "SIMBOLOS", "SYMBOL", "SYMBOLS", "TEXTO", "TEXT", "TEXTOS",
    "COTA", "COTAS", "DIMENSION", "DIMENSIONS", "BALON", "BALOON", "BUBBLE",
    "YAZI", "YAZISI", "ETIKET", "ETIKETLER", "ROTULO", "ROTULOS", "LABEL", "LABELS",
}
BELIRSIZ_KIRIS_IPUCLARI = {"CADENA", "CADENAS", "CHAIN", "CHAINS"}
SADECE_ANOTASYON_TURLERI = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "LEADER", "MLEADER"}


@dataclass
class KatmanSonuc:
    katmanlar: dict = field(default_factory=dict)
    tanimsiz: list = field(default_factory=list)
    bulgular: list = field(default_factory=list)


def normalize(ad):
    ad = str(ad).upper().replace("İ", "I").replace("Ş", "S")
    ad = ad.replace("Ğ", "G").replace("Ü", "U")
    ad = ad.replace("Ö", "O").replace("Ç", "C")
    return "".join(
        char for char in unicodedata.normalize("NFKD", ad)
        if not unicodedata.combining(char)
    )


def katmanlari_listele(doc):
    katmanlar = {layer.dxf.name for layer in doc.layers}
    try:
        for e in doc.modelspace():
            if hasattr(e.dxf, "layer"):
                katmanlar.add(e.dxf.layer)
    except Exception:
        pass
    return sorted(katmanlar)


def _katman_turleri(doc):
    turler = {}
    try:
        for collection in (doc.layouts, doc.blocks):
            for layout in collection:
                for entity in layout:
                    layer = entity.dxf.get("layer")
                    if layer:
                        turler.setdefault(layer, set()).add(entity.dxftype())
    except Exception:
        return {}
    return turler


def _siniflandir(ad):
    temiz = normalize(ad)
    parcalar = temiz.replace("-", "_").replace(" ", "_").split("_")
    bulunan = []

    for kategori, anahtarlar in ESLESMELER.items():
        if kategori in ("KIRIS", "PERDE") and "EKSEN" in parcalar:
            continue

        tam_set = {normalize(t) for t in TAM_ESLESME.get(kategori, ())}
        if any(p in tam_set for p in parcalar):
            bulunan.append(kategori)
            continue

        for anahtar in anahtarlar:
            anahtar = normalize(anahtar)
            if any(p == anahtar or p.startswith(anahtar) for p in parcalar):
                bulunan.append(kategori)
                break

    return bulunan


def _katman_baglam(ad, kategoriler):
    """Return contextual reason when a name is annotation/view-only or ambiguous."""
    tokens = set(normalize(ad).replace("-", "_").replace(" ", "_").split("_"))
    structural = set(kategoriler) & {"KOLON", "KIRIS", "PERDE"}
    view_tokens = tokens & GORUNUS_EKLERI
    view_tokens.update(token for token in tokens
                       if token.startswith(("DET", "DETAIL", "SECCION", "SECTION", "ELEVACION", "ELEVATION", "CORTE")))
    if structural and view_tokens:
        return "GORUNUS", sorted(view_tokens)
    if "KIRIS" in kategoriler and tokens & KIRIS_GRAFIK_EKLERI:
        return "GRAFIK", sorted(tokens & KIRIS_GRAFIK_EKLERI)
    if "KOLON" in kategoriler and tokens & KOLON_GRAFIK_EKLERI:
        return "GRAFIK", sorted(tokens & KOLON_GRAFIK_EKLERI)
    if "AKS" in kategoriler and tokens & AKS_ANOTASYON_EKLERI:
        return "ANOTASYON", sorted(tokens & AKS_ANOTASYON_EKLERI)
    return None


def _kiris_katmani_adayi(ad):
    tokens = set(normalize(ad).replace("-", "_").replace(" ", "_").split("_"))
    return bool(tokens & BELIRSIZ_KIRIS_IPUCLARI)




PROGRAM_ETIKETLERI = (
    ISARET_AKS,
    ISARET_KIRIS_EKSEN,
    ISARET_PERDE_EKSEN,
    ISARET_HATA,
)


def _program_uretimi_katmanlari(doc):
    """
    Yalnızca bütün nesneleri program etiketi taşıyan katmanları döndürür.
    Model alanı, kağıt alanları ve bloklar kontrol edilir.
    Herhangi bir tarama hatasında hiçbir katman gizlenmez.
    """
    durumlar = {}

    try:
        koleksiyonlar = (doc.layouts, doc.blocks)

        for koleksiyon in koleksiyonlar:
            for layout in koleksiyon:
                for entity in layout:
                    if not hasattr(entity, "dxf"):
                        continue

                    katman = entity.dxf.layer
                    isaretli = any(
                        isaretli_mi(entity, etiket=etiket)
                        for etiket in PROGRAM_ETIKETLERI
                    )

                    durumlar.setdefault(katman, []).append(isaretli)

    except Exception:
        return set()

    return {
        katman
        for katman, durumlar_listesi in durumlar.items()
        if durumlar_listesi and all(durumlar_listesi)
    }


def katman_tani(doc, secimler=None):
    mevcut = katmanlari_listele(doc)
    turler = _katman_turleri(doc)
    program_katmanlari = _program_uretimi_katmanlari(doc)
    secimler = secimler or {}

    sonuc = KatmanSonuc(katmanlar={k: [] for k in KATEGORILER})
    secilmis = {}

    for kategori, adlar in secimler.items():
        kategori = kategori.upper()
        if kategori not in KATEGORILER:
            raise ValueError(f"Bilinmeyen kategori: {kategori}")
        if isinstance(adlar, str):
            adlar = [adlar]
        for ad in adlar:
            if ad not in mevcut:
                raise ValueError(f"DXF içinde katman bulunamadı: {ad}")
            secilmis.setdefault(ad, []).append(kategori)

    for ad in mevcut:
        if ad in secilmis:
            # One source layer can contain geometry consumed independently by
            # multiple analysis engines (for example beams plus grid lines).
            # An explicit role mapping is authoritative; layer names remain
            # hints and do not force the engines to classify each entity alike.
            for kategori in dict.fromkeys(secilmis[ad]):
                sonuc.katmanlar[kategori].append(ad)
            continue

        kategoriler = _siniflandir(ad)

        # User selection is explicit and remains authoritative. Context filters
        # only prevent uncertain name-only auto-classification.
        context = None if ad in secilmis else _katman_baglam(ad, kategoriler)
        if context:
            kind, tokens = context
            sonuc.tanimsiz.append(ad)
            sonuc.bulgular.append(Bulgu(
                "KATMAN_BAGLAMI_BELIRSIZ", "UYARI",
                f"{ad} adı {kind.lower()} bağlamına işaret ediyor; otomatik geometri katmanı seçilmedi.",
                detay={"katman": ad, "ad_kategorileri": kategoriler, "baglam": kind,
                       "baglam_anahtarlari": tokens},
            ))
            continue

        if (kategoriler and turler.get(ad)
                and turler[ad] <= SADECE_ANOTASYON_TURLERI):
            sonuc.tanimsiz.append(ad)
            sonuc.bulgular.append(Bulgu(
                "KATMAN_YALNIZ_ANOTASYON", "UYARI",
                f"{ad} katmanında yalnız metin/ölçülendirme nesneleri var; otomatik geometri katmanı seçilmedi.",
                detay={"katman": ad, "ad_kategorileri": kategoriler,
                       "kaynak_turler": sorted(turler[ad]),
                       "neden": "katman adı geometri nesnesi varlığını kanıtlamaz"},
            ))
            continue

        if not kategoriler and _kiris_katmani_adayi(ad):
            sonuc.tanimsiz.append(ad)
            sonuc.bulgular.append(Bulgu(
                "KATMAN_ADAYI_BELIRSIZ", "UYARI",
                f"{ad} kirişle ilişkili olabilir; katman adı tek başına otomatik seçim için yeterli değil.",
                detay={"katman": ad, "kategori_adayi": "KIRIS",
                       "neden": "CADENA/CADENAS katmanının bağ kirişi, zincir veya başka çizim semantiği olduğu ayırt edilemedi"},
            ))
            continue

        if len(kategoriler) == 1:
            sonuc.katmanlar[kategoriler[0]].append(ad)
        elif len(kategoriler) > 1:
            sonuc.bulgular.append(
                Bulgu(
                    "KATMAN_BELIRSIZ",
                    "UYARI",
                    f"{ad} birden fazla kategoriyle eşleşiyor: {', '.join(kategoriler)}",
                )
            )
            sonuc.tanimsiz.append(ad)
        else:
            if ad not in program_katmanlari:
                sonuc.tanimsiz.append(ad)

    if sonuc.tanimsiz:
        sonuc.bulgular.append(
            Bulgu(
                "KATMAN_TANIMSIZ",
                "BILGI",
                f"{len(sonuc.tanimsiz)} katman otomatik tanınamadı.",
            )
        )

    for kategori in KATEGORILER:
        if not sonuc.katmanlar[kategori]:
            sonuc.bulgular.append(
                Bulgu(
                    f"{kategori}_KATMANI_BULUNAMADI",
                    "UYARI",
                    f"{kategori} kategorisinde tanınan katman yok.",
                )
            )

    return sonuc
