import math
from dataclasses import dataclass, field
from enum import Enum
from ezdxf.math import Matrix44
from pafta.hata import Bulgu
from pafta.geometri import dikdortgen_kenar_olculeri
from pafta.katman import _siniflandir
from ortak import (
    katmandakiler,
    kose_listesi,
    merkez,
)


class KolonOlcuDurumu(str, Enum):
    KESIN = "KESIN"
    YAKLASIK = "YAKLASIK"
    BELIRSIZ = "BELIRSIZ"


@dataclass
class KolonBilgi:
    merkez: tuple[float, float]
    alan: float
    kutu: tuple[float, float, float, float]
    tur: str  # "POLYLINE", "CIRCLE" veya "INSERT"
    entity: object = None
    handle: str = ""
    katman: str = ""
    kose_sayisi: int = 0
    kisa_kenar: float = 0.0
    uzun_kenar: float = 0.0
    olcu_durumu: KolonOlcuDurumu = KolonOlcuDurumu.BELIRSIZ
    geometri_noktalari: tuple[tuple[float, float], ...] = ()
    kaynak_handle: str = ""
    kaynak_handleleri: tuple[str, ...] = ()
    kaynak_insert_handle: str = ""
    insert_zinciri: tuple[str, ...] = ()
    yerlesim_kimligi: str = ""
    yerlesim_satir: int | None = None
    yerlesim_sutun: int | None = None
    kaynak_iliskileri: tuple[dict, ...] = ()


@dataclass
class KolonAnalizSonucu:
    kolonlar: list[KolonBilgi] = field(default_factory=list)
    merkezler: list[tuple[float, float]] = field(default_factory=list)
    kisa_kenarlar: list[float] = field(default_factory=list)
    acik_kapatilan: int = 0
    cakisik_kolon_sayisi: int = 0
    gecersiz_sayisi: int = 0
    cakisik_blok_sayisi: int = 0
    sifir_olcek_sayisi: int = 0
    bulgular: list[Bulgu] = field(default_factory=list)


def poligon_alani(pts):
    n = len(pts)
    if n < 3:
        return 0.0
    a2 = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a2 += x0 * y1 - x1 * y0
    return abs(a2) / 2.0


def kolon_cakisik_mi(k1: KolonBilgi, k2: KolonBilgi, tol_mesafe: float) -> bool:
    dist_m = math.dist(k1.merkez, k2.merkez)
    if dist_m > tol_mesafe:
        return False

    if k1.alan > 0 and k2.alan > 0:
        fark_alan = abs(k1.alan - k2.alan)
        maks_alan = max(k1.alan, k2.alan)
        if fark_alan / maks_alan > 0.05:
            return False

    w1, h1 = k1.kutu[2] - k1.kutu[0], k1.kutu[3] - k1.kutu[1]
    w2, h2 = k2.kutu[2] - k2.kutu[0], k2.kutu[3] - k2.kutu[1]
    if abs(w1 - w2) > tol_mesafe * 2 or abs(h1 - h2) > tol_mesafe * 2:
        return False

    return True


def _hucre_anahtari(pt, boyut):
    return (int(math.floor(pt[0] / boyut)), int(math.floor(pt[1] / boyut)))


def _komsular(izgara, pt, boyut):
    gx, gy = _hucre_anahtari(pt, boyut)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for item in izgara.get((gx + dx, gy + dy), ()):
                yield item


def _dikdortgen_line_donguleri(msp, katmanlar):
    """Return only exact, unambiguous four-LINE rectangular loops.

    Topology is formed from identical WCS endpoints rather than a proximity
    snap. Near endpoints therefore remain open/ambiguous and cannot silently
    merge separate source objects. Extra, duplicate, or branching edges make
    the connected component ineligible.
    """
    lines = []
    endpoint_edges = {}
    for entity in katmandakiler(msp, "LINE", katmanlar):
        handle = str(entity.dxf.get("handle", ""))
        try:
            start = tuple(float(v) for v in entity.dxf.start)
            end = tuple(float(v) for v in entity.dxf.end)
        except (TypeError, ValueError, OverflowError):
            continue
        if (len(start) != 3 or len(end) != 3
                or not all(math.isfinite(v) for v in (*start, *end))
                or start == end):
            continue
        index = len(lines)
        lines.append((entity, handle, start, end))
        endpoint_edges.setdefault(start, []).append(index)
        endpoint_edges.setdefault(end, []).append(index)

    adjacency = [set() for _ in lines]
    for incident in endpoint_edges.values():
        for index in incident:
            adjacency[index].update(other for other in incident if other != index)

    visited = set()
    for initial in range(len(lines)):
        if initial in visited:
            continue
        stack = [initial]
        visited.add(initial)
        component = []
        while stack:
            index = stack.pop()
            component.append(index)
            for other in adjacency[index]:
                if other not in visited:
                    visited.add(other)
                    stack.append(other)
        if len(component) != 4:
            continue

        component_set = set(component)
        nodes = {
            endpoint
            for index in component
            for endpoint in lines[index][2:4]
        }
        if len(nodes) != 4:
            continue
        incident_by_node = {
            node: [index for index in endpoint_edges[node] if index in component_set]
            for node in nodes
        }
        if any(len(incident) != 2 for incident in incident_by_node.values()):
            continue
        # A rectangular plan section must be planar in one WCS elevation.
        if len({node[2] for node in nodes}) != 1:
            continue

        start_node = min(nodes)
        current = start_node
        used_edges = set()
        ordered = []
        for _ in range(4):
            choices = [index for index in incident_by_node[current] if index not in used_edges]
            if len(choices) == 2 and not used_edges:
                choices = [min(choices)]
            if len(choices) != 1:
                ordered = []
                break
            edge_index = choices[0]
            used_edges.add(edge_index)
            ordered.append((current[0], current[1]))
            edge = lines[edge_index]
            current = edge[3] if edge[2] == current else edge[2]
        if not ordered or current != start_node or used_edges != component_set:
            continue

        class _ClosedOutline:
            closed = True

            def get_points(self, _format):
                return [(x, y, 0.0) for x, y in ordered]

        dimensions = dikdortgen_kenar_olculeri(_ClosedOutline())
        if dimensions is None:
            continue
        area = poligon_alani(ordered)
        if not math.isfinite(area) or area <= 0:
            continue
        source = tuple(sorted(lines[index][1] for index in component if lines[index][1]))
        yield ordered, dimensions, area, source, tuple(lines[index][0] for index in component)


def _insert_etkin_katman(entity, ins):
    """Blok içindeki katman 0, dış INSERT katmanını devralır."""
    return ins.dxf.layer if entity.dxf.layer.upper() == "0" else entity.dxf.layer


def _minsert_yerlesimleri(insert):
    """Return ezdxf MINSERT copies with their stable source row/column."""
    if insert.mcount <= 1:
        return [(insert, None, None)]
    refs = iter(insert.multi_insert())
    seen = set()
    result = []
    for row in range(insert.dxf.row_count):
        for col in range(insert.dxf.column_count):
            offset = (col * insert.dxf.column_spacing, row * insert.dxf.row_spacing)
            if offset in seen:
                continue
            seen.add(offset)
            try:
                result.append((next(refs), row + 1, col + 1))
            except StopIteration:
                return result
    return result


def _hatch_kolon_olculeri(hatch, matrix):
    """Tek düz poligon sınırını hem yerel hem dünya düzleminde doğrula."""
    if len(hatch.paths) != 1:
        return None
    path = hatch.paths[0]
    if not hasattr(path, "vertices") or not path.is_closed:
        return None
    vertices = list(path.vertices)
    if len(vertices) != 4 or any(
        len(v) > 2 and (not math.isfinite(float(v[2])) or abs(float(v[2])) > 1e-12)
        for v in vertices
    ):
        return None

    class _Dortgen:
        closed = True

        def __init__(self, points):
            self.points = points

        def get_points(self, _format):
            return [(x, y, 0) for x, y in self.points]

    local = [(float(v[0]), float(v[1])) for v in vertices]
    if not all(math.isfinite(c) for p in local for c in p):
        return None
    if dikdortgen_kenar_olculeri(_Dortgen(local)) is None:
        return None
    ocs = hatch.ocs()
    elevation = hatch.dxf.elevation.z
    transformed = [matrix.transform(ocs.to_wcs((x, y, elevation))) for x, y in local]
    if not all(math.isfinite(c) for p in transformed for c in p):
        return None
    # XY izdüşümü gerçek kenar uzunluğu değildir; dünya düzlemine eğik
    # sınırların ölçüsünü kesin kabul etme. Sabit elevation geçerlidir.
    for i, p in enumerate(transformed):
        edge = transformed[(i + 1) % 4] - p
        if abs(edge.z) > edge.magnitude * 1e-12:
            return None
    points = [(p.x, p.y) for p in transformed]
    sides = dikdortgen_kenar_olculeri(_Dortgen(points))
    if sides is None:
        return None
    return points, sides


def _ayni_blok_geometrisi(ilk, ikinci):
    """Yalnızca türü ve bütün doğrulanmış sınır noktaları eşleşenleri birleştir."""
    if ilk is None or ikinci is None or ilk[0] != ikinci[0]:
        return False
    a, b = ilk[1], ikinci[1]
    extent = max(math.dist(a[0], p) for p in a)
    tolerance = max(extent * 1e-9, 1e-9)
    return all(any(math.dist(p, q) <= tolerance for q in b) for p in a) and all(
        any(math.dist(q, p) <= tolerance for p in a) for q in b
    )


def _eski_blok_adayi(entity, matrix):
    """Nesne OCS merkezini ve doğrulanabilir sınırını INSERT ile dönüştür."""
    tur = entity.dxftype()
    ocs = entity.ocs()
    if tur == "LWPOLYLINE":
        pts = kose_listesi(entity)
        if not entity.closed or len(pts) < 3:
            return None
        mx, my = merkez(pts)
        elevation = entity.dxf.get("elevation", 0)
        local_center = ocs.to_wcs((mx, my, elevation))
        shape = None
        if dikdortgen_kenar_olculeri(entity) is not None and len(pts) == 4:
            vertices = [matrix.transform(ocs.to_wcs((x, y, elevation))) for x, y in pts]
            if all(math.isfinite(c) for p in vertices for c in p):
                shape = ("rect", tuple((p.x, p.y, p.z) for p in vertices))
    elif tur == "CIRCLE":
        radius = float(entity.dxf.radius)
        if not math.isfinite(radius) or radius <= 0:
            return None
        local_center = ocs.to_wcs(entity.dxf.center)
        vertices = [matrix.transform(p) for p in entity.vertices((0, 90, 180, 270))]
        shape = ("circle", tuple((p.x, p.y, p.z) for p in vertices)) if all(
            math.isfinite(c) for p in vertices for c in p
        ) else None
    else:
        return None
    point = matrix.transform(local_center)
    if not all(math.isfinite(v) for v in (point.x, point.y, point.z)):
        return None
    return (point.x, point.y), shape


def _plan_kolon_kanitlari(block, katmanlar):
    """Genel katmandaki sınırları aks ve iç tarama kanıtıyla ayır."""
    if block is None:
        return None
    # Katman adı dışında, görünüşün kolon içerdiğine ilişkin çizim notu gerekir.
    metinler = [e.dxf.text.upper() for e in block.query("TEXT")]
    if not any(any(w in text for w in ("COLUMN", "KOLON", "SUTUN", "POTEAU")) for text in metinler):
        return None
    axes = ({}, {})
    tarama = []
    for line in block.query("LINE"):
        a, b = line.dxf.start, line.dxf.end
        if not all(math.isfinite(v) for v in (*a, *b)):
            continue
        if "AKS" in _siniflandir(line.dxf.layer):
            if abs(a.x - b.x) < 1e-7 and abs(a.y - b.y) > 1e-7:
                axes[0].setdefault(round(a.x, 7), []).extend((a.y, b.y))
            elif abs(a.y - b.y) < 1e-7 and abs(a.x - b.x) > 1e-7:
                axes[1].setdefault(round(a.y, 7), []).extend((a.x, b.x))
        elif "HATCH" in line.dxf.layer.upper() and abs(a.x - b.x) > 1e-7 and abs(a.y - b.y) > 1e-7:
            tarama.append((a, b))
    if len(axes[0]) < 2 or len(axes[1]) < 2:
        return None
    bulunan = set()
    katman_bulunan = set()
    for pl in block.query("LWPOLYLINE"):
        katman = pl.dxf.layer.upper()
        if katman not in katmanlar or "KOLON" in _siniflandir(katman):
            continue
        sides = dikdortgen_kenar_olculeri(pl)
        pts = kose_listesi(pl)
        if sides is None or len(pts) != 4 or pl.dxf.get("extrusion", (0, 0, 1)) != (0, 0, 1):
            continue
        # Yalnızca eksenlere paralel sınırlar ve içindeki paralel taramalar.
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        tol = max(sides) * 1e-7
        if any(min(abs(x-x0), abs(x-x1)) > tol or min(abs(y-y0), abs(y-y1)) > tol for x, y in pts):
            continue
        cx, cy = (x0+x1)/2, (y0+y1)/2
        dik = any(abs(x-cx) <= tol and min(v) <= cy <= max(v) for x, v in axes[0].items())
        yat = any(abs(y-cy) <= tol and min(v) <= cx <= max(v) for y, v in axes[1].items())
        if not (dik and yat):
            continue
        ic = [(a, b) for a, b in tarama if all(
            x0-tol <= p.x <= x1+tol and y0-tol <= p.y <= y1+tol for p in (a, b)
        )]
        if len(ic) < 3:
            continue
        a, b = ic[0]
        dx, dy = b.x-a.x, b.y-a.y
        paralel = sum(abs(dx*(q.y-p.y)-dy*(q.x-p.x)) <= 1e-7 * math.hypot(dx, dy) * math.hypot(q.x-p.x, q.y-p.y) for p, q in ic)
        if paralel >= 3:
            bulunan.add(pl.dxf.handle)
            katman_bulunan.add(katman)
    return (bulunan, katman_bulunan) if bulunan else None


def kolonlari_isle(doc, msp, katmanlar, ayar, duzelt=True) -> KolonAnalizSonucu:
    sonuc = KolonAnalizSonucu()
    tol_uc = ayar.tol_uc
    tol_cakisma = tol_uc * 0.2
    hucre_boyutu = max(tol_cakisma * 2.0, 1e-3)

    fiziksel_izgara: dict[tuple[int, int], list[tuple[KolonBilgi, object]]] = {}
    birim_matrisi = Matrix44()

    # --- 1. LWPOLYLINE Kolonlar ---
    for pl in katmandakiler(msp, "LWPOLYLINE", katmanlar):
        handle = pl.dxf.handle if hasattr(pl.dxf, "handle") else ""
        pts = kose_listesi(pl)

        if not all(math.isfinite(float(c)) for point in pts for c in point):
            sonuc.gecersiz_sayisi += 1
            sonuc.bulgular.append(Bulgu(
                "KOLON_GECERSIZ", "UYARI",
                "Sonlu olmayan koordinat içeren polyline kolon analizi dışında bırakıldı.",
                handle=handle,
            ))
            continue

        if len(pts) < 3:
            sonuc.gecersiz_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KOLON_GECERSIZ",
                    "UYARI",
                    f"3 köşeden az polyline analiz dışında bırakıldı ({len(pts)} köşe)",
                    konum=pts[0] if pts else None,
                    handle=handle,
                )
            )
            continue

        if not pl.closed:
            d_uc = math.dist(pts[0], pts[-1])
            if d_uc <= tol_uc:
                if duzelt:
                    # Kapanış sırasında gerçek köşeleri koru.
                    pl.closed = True
                sonuc.acik_kapatilan += 1
                sonuc.bulgular.append(
                    Bulgu(
                        "KOLON_ACIK_KAPATILDI",
                        "BILGI",
                        f"Uçları yakın ({d_uc:.2f} <= {tol_uc}) açık kolon polyline'ı kapatıldı",
                        konum=pts[0],
                        handle=handle,
                    )
                )
            else:
                sonuc.bulgular.append(
                    Bulgu(
                        "KOLON_ACIK_KAPATILAMADI",
                        "UYARI",
                        f"Uçları uzak ({d_uc:.2f} > {tol_uc}) açık kolon polyline'ı kapatılmadı",
                        konum=pts[0],
                        handle=handle,
                    )
                )
                # Açık ve uçları tolerans dışında kalan polyline geçerli
                # kolon geometrisi değildir; sonraki analizlere aktarma.
                continue

        px = [p[0] for p in pts]
        py = [p[1] for p in pts]
        min_x, max_x = min(px), max(px)
        min_y, max_y = min(py), max(py)
        w, h = max_x - min_x, max_y - min_y
        kenar_olculeri = dikdortgen_kenar_olculeri(pl)
        if kenar_olculeri is None:
            # Dikdörtgen olarak doğrulanmayan şekillerde eski çevreleyen kutu
            # değerlerini koru; bu değerler gerçek dikdörtgen kenarı değildir.
            kisa_kenar, uzun_kenar = min(w, h), max(w, h)
            olcu_durumu = (
                KolonOlcuDurumu.YAKLASIK
                if all(math.isfinite(v) for v in (kisa_kenar, uzun_kenar))
                and kisa_kenar > 0
                else KolonOlcuDurumu.BELIRSIZ
            )
        else:
            kisa_kenar, uzun_kenar = kenar_olculeri
            olcu_durumu = KolonOlcuDurumu.KESIN
        m = merkez(pts)
        alan = poligon_alani(pts)

        kb = KolonBilgi(
            merkez=m,
            alan=alan,
            kutu=(min_x, min_y, max_x, max_y),
            tur="POLYLINE",
            entity=pl,
            handle=handle,
            katman=pl.dxf.layer,
            kose_sayisi=len(pts),
            kisa_kenar=kisa_kenar,
            uzun_kenar=uzun_kenar,
            olcu_durumu=olcu_durumu,
            geometri_noktalari=tuple((float(x), float(y)) for x, y in pts)
            if kenar_olculeri is not None and pl.dxf.get("extrusion", (0, 0, 1)) == (0, 0, 1)
            else (),
            kaynak_handle=handle,
            kaynak_handleleri=(handle,) if handle else (),
        )

        aday = _eski_blok_adayi(pl, birim_matrisi)
        shape = aday[1] if aday else None
        if any(_ayni_blok_geometrisi(shape, mevcut[1])
               for mevcut in _komsular(fiziksel_izgara, m, hucre_boyutu)):
            if duzelt:
                msp.delete_entity(pl)
            sonuc.cakisik_kolon_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KOLON_CAKISIK",
                    "BILGI",
                    "Çakışık kolon polyline'ı elendi",
                    konum=m,
                    handle=handle,
                )
            )
            continue

        fiziksel_izgara.setdefault(_hucre_anahtari(m, hucre_boyutu), []).append((kb, shape))
        sonuc.kolonlar.append(kb)
        sonuc.merkezler.append(m)
        sonuc.kisa_kenarlar.append(kb.kisa_kenar)

    # --- 2. CIRCLE (Dairesel) Kolonlar ---
    for c in katmandakiler(msp, "CIRCLE", katmanlar):
        handle = c.dxf.handle if hasattr(c.dxf, "handle") else ""
        r = float(c.dxf.radius)
        try:
            normal = tuple(float(v) for v in c.dxf.get("extrusion", (0, 0, 1)))
            center_wcs = c.ocs().to_wcs(c.dxf.center)
            m = (float(center_wcs.x), float(center_wcs.y))
        except (ArithmeticError, TypeError, ValueError, AttributeError):
            normal = ()
            m = None
        normal_xy = (
            len(normal) == 3
            and all(math.isfinite(v) for v in normal)
            and abs(normal[0]) <= 1e-10
            and abs(normal[1]) <= 1e-10
            and abs(abs(normal[2]) - 1.0) <= 1e-10
        )
        if not normal_xy or m is None or not all(math.isfinite(v) for v in m):
            sonuc.gecersiz_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KOLON_DUZLEM_DESTEKLENMIYOR",
                    "UYARI",
                    "Düz XY düzleminde olmayan veya WCS merkezi hesaplanamayan CIRCLE kolon geometrisi dışlandı.",
                    konum=m,
                    handle=handle,
                    detay={"extrusion": normal or None},
                )
            )
            continue
        if not math.isfinite(r):
            sonuc.gecersiz_sayisi += 1
            sonuc.bulgular.append(Bulgu(
                "KOLON_GECERSIZ", "UYARI",
                "Sonlu olmayan yarıçaplı dairesel kolon geometrisi analiz dışında bırakıldı.",
                konum=m, handle=handle,
            ))
            continue
        if r <= 0:
            if duzelt:
                msp.delete_entity(c)
            sonuc.gecersiz_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KOLON_GECERSIZ",
                    "UYARI",
                    f"Sıfır/negatif yarıçaplı dairesel kolon elendi (r={r})",
                    konum=m,
                    handle=handle,
                )
            )
            continue

        cap = 2.0 * r
        kb = KolonBilgi(
            merkez=m,
            alan=math.pi * r * r,
            kutu=(m[0] - r, m[1] - r, m[0] + r, m[1] + r),
            tur="CIRCLE",
            entity=c,
            handle=handle,
            katman=c.dxf.layer,
            kisa_kenar=cap,
            uzun_kenar=cap,
            olcu_durumu=KolonOlcuDurumu.KESIN,
            kaynak_handle=handle,
            kaynak_handleleri=(handle,) if handle else (),
        )

        aday = _eski_blok_adayi(c, birim_matrisi)
        shape = aday[1] if aday else None
        if any(_ayni_blok_geometrisi(shape, mevcut[1])
               for mevcut in _komsular(fiziksel_izgara, m, hucre_boyutu)):
            if duzelt:
                msp.delete_entity(c)
            sonuc.cakisik_kolon_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "KOLON_CAKISIK",
                    "BILGI",
                    "Çakışık dairesel kolon elendi",
                    konum=m,
                    handle=handle,
                )
            )
            continue

        fiziksel_izgara.setdefault(_hucre_anahtari(m, hucre_boyutu), []).append((kb, shape))
        sonuc.kolonlar.append(kb)
        sonuc.merkezler.append(m)
        sonuc.kisa_kenarlar.append(cap)

    # --- 2b. Four-source-LINE rectangular column outlines ---
    for points, sides, area, source_handles, source_entities in _dikdortgen_line_donguleri(msp, katmanlar):
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        center = (sum(xs) / 4.0, sum(ys) / 4.0)
        elevation = float(source_entities[0].dxf.start.z)
        shape = ("rect", tuple((x, y, elevation) for x, y in points))
        existing = next((item for item in _komsular(fiziksel_izgara, center, hucre_boyutu)
                         if _ayni_blok_geometrisi(shape, item[1])), None)
        if existing is not None:
            current = existing[0]
            current.kaynak_handleleri = tuple(dict.fromkeys(
                (*current.kaynak_handleleri, *source_handles)
            ))
            continue

        handle = source_handles[0] if source_handles else ""
        kolon = KolonBilgi(
            merkez=center,
            alan=area,
            kutu=(min(xs), min(ys), max(xs), max(ys)),
            tur="LINE_LOOP",
            entity=None,
            handle=handle,
            katman=source_entities[0].dxf.layer,
            kose_sayisi=4,
            kisa_kenar=sides[0],
            uzun_kenar=sides[1],
            olcu_durumu=KolonOlcuDurumu.KESIN,
            geometri_noktalari=tuple(points),
            kaynak_handle=handle,
            kaynak_handleleri=source_handles,
        )
        fiziksel_izgara.setdefault(_hucre_anahtari(center, hucre_boyutu), []).append((kolon, shape))
        sonuc.kolonlar.append(kolon)
        sonuc.merkezler.append(center)
        sonuc.kisa_kenarlar.append(sides[0])

    # --- 3. INSERT (Blok) Kolonlar ---
    secili_katmanlar = {katman.upper() for katman in katmanlar}
    plan_kanitlari = {}
    genel_katmanlar = set()
    for referans in msp.query("INSERT"):
        kanit = _plan_kolon_kanitlari(doc.blocks.get(referans.dxf.name), secili_katmanlar)
        if kanit:
            plan_kanitlari[referans.dxf.name] = kanit[0]
            genel_katmanlar.update(kanit[1])
    for ins in msp.query("INSERT"):
        blk = doc.blocks.get(ins.dxf.name)
        hatchler = [
            e for e in blk or ()
            if e.dxftype() == "HATCH" and _insert_etkin_katman(e, ins).upper() in secili_katmanlar
        ]
        dis_katman_secili = ins.dxf.layer.upper() in secili_katmanlar
        eskiler = [
            e for e in blk or ()
            if e.dxftype() in ("LWPOLYLINE", "CIRCLE")
            and (e.dxf.layer.upper() in secili_katmanlar
                 or (e.dxf.layer.upper() == "0" and dis_katman_secili))
        ]
        if not hatchler and not eskiler and not dis_katman_secili:
            continue
        handle = ins.dxf.handle if hasattr(ins.dxf, "handle") else ""
        ad = ins.dxf.name

        xs = ins.dxf.get("xscale", 1.0)
        ys = ins.dxf.get("yscale", 1.0)
        if abs(xs) < 1e-6 or abs(ys) < 1e-6:
            sonuc.sifir_olcek_sayisi += 1
            sonuc.bulgular.append(
                Bulgu(
                    "BLOK_SIFIR_OLCEK",
                    "HATA",
                    f"{ad} bloğunda sıfır ölçek bulundu, hayalet kolon oluşturulmadı",
                    handle=handle,
                )
            )
            continue

        adaylar = []
        for yerlesim, row, col in _minsert_yerlesimleri(ins):
            matrix = yerlesim.matrix44()
            for hatch in hatchler:
                olcu = _hatch_kolon_olculeri(hatch, matrix)
                if olcu is not None:
                    pts, sides = olcu
                    bm = (sum(p[0] for p in pts) / 4, sum(p[1] for p in pts) / 4)
                    z = matrix.transform(hatch.ocs().to_wcs((0, 0, hatch.dxf.elevation.z))).z
                    shape = ("rect", tuple((x, y, z) for x, y in pts))
                    adaylar.append((bm, pts, sides, _insert_etkin_katman(hatch, ins), shape,
                                    hatch.dxf.get("handle", ""), row, col))
            for entity in eskiler:
                etkin_katman = _insert_etkin_katman(entity, ins).upper()
                if etkin_katman in genel_katmanlar:
                    if entity.dxftype() != "LWPOLYLINE" or entity.dxf.handle not in plan_kanitlari.get(ins.dxf.name, set()):
                        sonuc.bulgular.append(Bulgu(
                            "KOLON_ADAYI_BELIRSIZ", "UYARI",
                            "Genel katmandaki nesne kolon için yeterli aks ve tarama kanıtı taşımıyor; değerlendirme dışında bırakıldı.",
                            handle=handle,
                        ))
                        continue
                    olcu = dikdortgen_kenar_olculeri(entity)
                    aday = _eski_blok_adayi(entity, matrix)
                    if aday is not None and aday[1] is not None:
                        bm, shape = aday
                        points3 = shape[1]
                        if max(p[2] for p in points3) - min(p[2] for p in points3) <= max(olcu) * 1e-12:
                            class _Dortgen:
                                closed = True
                                def get_points(self, _format):
                                    return [(p[0], p[1], 0) for p in points3]
                            sides = dikdortgen_kenar_olculeri(_Dortgen())
                            if sides is not None:
                                adaylar.append((bm, [(p[0], p[1]) for p in points3], sides, entity.dxf.layer, shape,
                                                entity.dxf.get("handle", ""), row, col))
                    continue
                aday = _eski_blok_adayi(entity, matrix)
                if aday is not None:
                    bm, shape = aday
                    katman = ins.dxf.layer if entity.dxf.layer == "0" else entity.dxf.layer
                    adaylar.append((bm, None, None, katman, shape, entity.dxf.get("handle", ""), row, col))

        for bm, pts, sides, katman, shape, child_handle, row, col in adaylar:
            placement_id = f"r{row}:c{col}" if row is not None else ""
            relation = {
                "cocuk_handle": child_handle,
                "ebeveyn_insert_handle": handle,
                "insert_zinciri": (handle,),
                "yerlesim_kimligi": placement_id,
            }
            mevcut = next((item for item in _komsular(fiziksel_izgara, bm, hucre_boyutu)
                           if _ayni_blok_geometrisi(shape, item[1])), None)
            if mevcut is not None:
                eski = mevcut[0]
                relation_keys = {(x.get("cocuk_handle"), x.get("ebeveyn_insert_handle"), x.get("yerlesim_kimligi")) for x in eski.kaynak_iliskileri}
                if (child_handle, handle, placement_id) not in relation_keys:
                    eski.kaynak_iliskileri = eski.kaynak_iliskileri + (relation,)
                if sides and eski.olcu_durumu == KolonOlcuDurumu.BELIRSIZ:
                    eski.alan = sides[0] * sides[1]
                    eski.kutu = (min(p[0] for p in pts), min(p[1] for p in pts),
                                 max(p[0] for p in pts), max(p[1] for p in pts))
                    eski.entity, eski.handle, eski.katman = ins, handle, katman
                    eski.kose_sayisi = 4
                    eski.kisa_kenar, eski.uzun_kenar = sides
                    eski.olcu_durumu = KolonOlcuDurumu.KESIN
                    sonuc.kisa_kenarlar.append(sides[0])
                sonuc.cakisik_blok_sayisi += 1
                sonuc.bulgular.append(
                    Bulgu(
                        "BLOK_CAKISIK", "BILGI",
                        f"{ad} bloğunda çakışık geometri tespit edildi",
                        konum=bm, handle=handle,
                    )
                )
                continue

            kb = KolonBilgi(
                merkez=bm,
                alan=sides[0] * sides[1] if sides else 0.0,
                kutu=(min(p[0] for p in pts), min(p[1] for p in pts),
                      max(p[0] for p in pts), max(p[1] for p in pts)) if pts else (bm[0], bm[1], bm[0], bm[1]),
                tur="INSERT",
                entity=ins,
                handle=handle,
                katman=katman,
                kose_sayisi=4 if pts else 0,
                kisa_kenar=sides[0] if sides else 0.0,
                uzun_kenar=sides[1] if sides else 0.0,
                olcu_durumu=KolonOlcuDurumu.KESIN if sides else KolonOlcuDurumu.BELIRSIZ,
                geometri_noktalari=tuple((float(p[0]), float(p[1])) for p in pts)
                if pts and sides else (),
                kaynak_handle=child_handle,
                kaynak_handleleri=(child_handle,) if child_handle else (),
                kaynak_insert_handle=handle,
                insert_zinciri=(handle,),
                yerlesim_kimligi=placement_id,
                yerlesim_satir=row,
                yerlesim_sutun=col,
                kaynak_iliskileri=(relation,),
            )
            fiziksel_izgara.setdefault(_hucre_anahtari(bm, hucre_boyutu), []).append((kb, shape))
            sonuc.kolonlar.append(kb)
            sonuc.merkezler.append(bm)
            if sides:
                sonuc.kisa_kenarlar.append(sides[0])

    return sonuc
