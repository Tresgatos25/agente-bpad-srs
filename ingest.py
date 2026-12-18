import json
import re
from pathlib import Path
from pypdf import PdfReader

PDF_DIR = Path("data/pdfs_srs")
OUT_PATH = Path("index/chunks.jsonl")


def limpiar_texto(texto: str) -> str:
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)
    return texto.strip()


def detectar_fuente(nombre_archivo: str) -> str:
    n = nombre_archivo.lower()
    if "bpadyt" in n or "11_02_04" in n or "rts" in n:
        return "RTS 11.02.04:24 (BPADyT)"
    if "ley" in n:
        return "Ley de Medicamentos (SRS)"
    if "bpad" in n or "verificacion" in n:
        return "Guía Verificación BPAD (SRS)"
    return nombre_archivo.replace("_", " ")


def detectar_seccion(texto: str) -> str:
    t = texto.lower()
    if any(k in t for k in ["frío", "frio", "refriger", "2 a 8", "2-8", "temperatura"]):
        return "Cadena de frío y temperatura"
    if any(k in t for k in ["antibiótico", "antibiotico", "aware", "receta"]):
        return "Dispensación y antibióticos"
    if any(k in t for k in ["estupefaciente", "psicotrópico", "psicotropico", "controlado"]):
        return "Medicamentos controlados"
    if any(k in t for k in ["vencido", "devoluci", "cuarentena", "segreg"]):
        return "Vencidos, cuarentena y devoluciones"
    if any(k in t for k in ["estante", "infraestructura", "iluminación", "ventilación", "10 cm"]):
        return "Infraestructura y almacenamiento"
    return "General"


def detectar_criticidad(texto: str) -> str:
    t = texto.lower()
    if "crítico" in t or "critico" in t:
        return "Crítico"
    if "mayor" in t:
        return "Mayor"
    if "menor" in t:
        return "Menor"
    return "No especificada"


def partir_texto(texto: str, max_chars: int = 900, overlap: int = 120):
    parrafos = [p.strip() for p in texto.split("\n\n") if p.strip()]
    chunks, actual = [], ""
    for p in parrafos:
        if len(actual) + len(p) + 2 <= max_chars:
            actual = f"{actual}\n\n{p}".strip()
        else:
            if actual:
                chunks.append(actual)
            if overlap and len(actual) > overlap:
                actual = f"{actual[-overlap:]}\n\n{p}"
            else:
                actual = p
    if actual:
        chunks.append(actual)
    return chunks


def construir_indice():
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    pdfs = sorted(PDF_DIR.glob("*.pdf"))
    if not pdfs:
        print(f"No se encontraron PDFs en {PDF_DIR}. Agrégalos antes de indexar.")
        return

    total = 0
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for pdf_path in pdfs:
            reader = PdfReader(str(pdf_path))
            fuente = detectar_fuente(pdf_path.stem)
            for idx, page in enumerate(reader.pages, start=1):
                texto = limpiar_texto(page.extract_text() or "")
                if not texto:
                    continue
                for c_idx, chunk in enumerate(partir_texto(texto), start=1):
                    record = {
                        "chunk_id": f"{pdf_path.stem}_p{idx}_c{c_idx}",
                        "doc_id": pdf_path.stem,
                        "fuente": fuente,
                        "seccion": detectar_seccion(chunk),
                        "criticidad": detectar_criticidad(chunk),
                        "pagina_inicio": idx,
                        "pagina_fin": idx,
                        "texto": chunk,
                    }
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                    total += 1

    print(f"Listo. Chunks generados: {total} -> {OUT_PATH}")


if __name__ == "__main__":
    construir_indice()
