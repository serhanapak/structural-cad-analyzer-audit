"""Opt-in, temporary DWG-to-DXF conversion adapters."""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

import ezdxf


class DwgDonusumHatasi(RuntimeError):
    """Conversion could not be completed without unresolved critical notices."""


def _rid() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(machine)
    if system == "darwin":
        return f"osx-{arch}" if arch else ""
    if system == "windows":
        return f"win-{arch}" if arch else ""
    if system == "linux":
        return f"linux-{arch}" if arch else ""
    return ""


def _acadsharp_command() -> list[str]:
    configured = os.environ.get("PAFTA_ACADSHARP_READER")
    candidates = [Path(configured)] if configured else []
    rid = _rid()
    if rid:
        name = "PaftaDwgReader.exe" if rid.startswith("win-") else "PaftaDwgReader"
        candidates.append(Path(__file__).resolve().parent / "dwg_sidecar" / "publish" / rid / name)
    candidates.append(Path(__file__).resolve().parent / "dwg_sidecar" / "bin" / "Release" / "net10.0" / "PaftaDwgReader.dll")

    for candidate in candidates:
        if candidate.is_file():
            if candidate.suffix.lower() == ".dll":
                dotnet = shutil.which("dotnet")
                if not dotnet:
                    raise DwgDonusumHatasi("ACadSharp yan süreci DLL olarak bulundu ancak .NET 10 runtime bulunamadı")
                return [dotnet, str(candidate)]
            if os.access(candidate, os.X_OK):
                return [str(candidate)]
            raise DwgDonusumHatasi(f"ACadSharp yan süreci çalıştırılabilir değil: {candidate}")

    if configured:
        raise DwgDonusumHatasi(f"PAFTA_ACADSHARP_READER dosyası bulunamadı: {configured}")
    raise DwgDonusumHatasi(
        "İsteğe bağlı ACadSharp yan süreci bulunamadı. Araç paketini derleyin veya "
        "PAFTA_ACADSHARP_READER ile çalıştırılabilir dosya/DLL yolunu belirtin."
    )


def acadsharp_dxf_hazirla(kaynak: str | Path, timeout: int = 600):
    """Convert one DWG to a private temporary DXF and return its owner and report."""
    source = Path(kaynak).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"DWG dosyası bulunamadı: {source}")
    owner = tempfile.TemporaryDirectory(prefix="pafta-acadsharp-")
    output = Path(owner.name) / "converted.dxf"
    command = [*_acadsharp_command(), "convert", str(source), str(output)]
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        owner.cleanup()
        raise DwgDonusumHatasi(f"ACadSharp yan süreci çalıştırılamadı: {exc}") from exc

    try:
        result = json.loads(process.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        owner.cleanup()
        detail = process.stderr.strip() or process.stdout.strip() or "yan süreç rapor üretmedi"
        raise DwgDonusumHatasi(f"ACadSharp yan süreç sonucu okunamadı: {detail}") from exc

    notices = result.get("notices") or []
    blocking = [n for n in notices if str(n.get("type", "")).lower() == "error"]
    if process.returncode != 0 or result.get("status") != "converted" or blocking:
        owner.cleanup()
        lines = [f"ACadSharp DWG dönüştürmesi güvenli biçimde tamamlanmadı (exit={process.returncode})."]
        if result.get("error"):
            lines.append(str(result["error"]))
        lines.extend(f"{n.get('type', 'Notice')}: {n.get('message', '')}" for n in notices[:30])
        if len(notices) > 30:
            lines.append(f"… {len(notices) - 30} ek okuyucu bildirimi")
        if process.stderr.strip():
            lines.append(process.stderr.strip()[:4000])
        raise DwgDonusumHatasi("\n".join(lines))

    if not output.is_file() or output.stat().st_size == 0:
        owner.cleanup()
        raise DwgDonusumHatasi("ACadSharp dönüşüm raporu başarılı olsa da geçerli çıktı dosyası yok")
    try:
        # Validate independently with the same DXF parser used by analysis.
        parsed = ezdxf.readfile(str(output))
    except Exception as exc:
        owner.cleanup()
        raise DwgDonusumHatasi(f"ACadSharp DXF çıktısı ezdxf tarafından okunamadı: {exc}") from exc

    converted_insunits = parsed.header.get("$INSUNITS", 0)
    source_insunits = result.get("insunits")
    if source_insunits is not None and int(converted_insunits) != int(source_insunits):
        owner.cleanup()
        raise DwgDonusumHatasi(
            f"ACadSharp birim başlığı tutarsız: DWG INSUNITS={source_insunits}, "
            f"üretilen DXF INSUNITS={converted_insunits}; analiz yapılmadı."
        )

    warning_counts: dict[str, int] = {}
    warning_samples: dict[str, str] = {}
    warning_details: dict[tuple[str, str], int] = {}
    for notice in notices:
        key = str(notice.get("type") or "Notice")
        message = str(notice.get("message") or "")
        warning_counts[key] = warning_counts.get(key, 0) + 1
        warning_samples.setdefault(key, message)
        warning_details[(key, message)] = warning_details.get((key, message), 0) + 1
    converted_measurement = parsed.header.get("$MEASUREMENT")
    source_measurement = result.get("measurement")
    if source_measurement is not None and converted_measurement is not None and int(source_measurement) != int(converted_measurement):
        key = "HeaderMetadata"
        message = (
            f"MEASUREMENT başlığı farklı: DWG={source_measurement}, "
            f"üretilen DXF={converted_measurement}; fiziksel birim kararı değildir."
        )
        warning_counts[key] = warning_counts.get(key, 0) + 1
        warning_samples.setdefault(key, message)
        warning_details[(key, message)] = warning_details.get((key, message), 0) + 1
    report = {
        "reader": "ACadSharp",
        "source_commit": "d7fd6b0",
        "source_project_version": "3.8.37",
        "status": "converted_with_warnings" if warning_counts else "converted",
        "dwg_version": result.get("dwgVersion"),
        "source_insunits": source_insunits,
        "insunits": converted_insunits,
        "source_measurement": source_measurement,
        "measurement": converted_measurement,
        "entity_count": result.get("entityCount"),
        "layer_count": result.get("layerCount"),
        "block_count": result.get("blockCount"),
        "dxf_entity_count": len(parsed.modelspace()),
        "dxf_header_insunits": parsed.header.get("$INSUNITS", 0),
        "warning_counts": warning_counts,
        "warning_samples": warning_samples,
        "warning_details": [
            {"type": kind, "message": message, "count": count}
            for (kind, message), count in sorted(warning_details.items())
        ],
        "warning_count": len(notices),
        "requires_review": bool(warning_counts),
        "output_bytes": output.stat().st_size,
    }
    return owner, output, report
