import json
import re
from pathlib import Path
import pandas as pd
import streamlit as st

INDEX_PATH = Path("index/chunks.jsonl")

st.set_page_config(page_title="AgenteSV · BPAD", layout="wide")


@st.cache_data
def cargar_indice() -> list[dict]:
    if not INDEX_PATH.exists():
        return []
    registros = []
    with INDEX_PATH.open("r", encoding="utf-8") as f:
        for linea in f:
            linea = linea.strip()
            if linea:
                registros.append(json.loads(linea))
    return registros


def buscar_fragmentos(
    registros: list[dict],
    consulta: str,
    fuentes_sel: list[str],
    secciones_sel: list[str],
    top_k: int = 8,
) -> list[dict]:
    terminos = [t for t in re.findall(r"\w+", consulta.lower()) if len(t) >= 3]
    resultados = []
    for r in registros:
        if fuentes_sel and r.get("fuente") not in fuentes_sel:
            continue
        if secciones_sel and "Todas" not in secciones_sel and r.get("seccion") not in secciones_sel:
            continue
        texto_lower = r.get("texto", "").lower()
        score = sum(texto_lower.count(t) for t in terminos)
        if score > 0:
            item = dict(r)
            item["score"] = score
            resultados.append(item)
    resultados.sort(key=lambda x: x["score"], reverse=True)
    return resultados[:top_k]


registros = cargar_indice()
fuentes_disponibles = sorted({r.get("fuente", "General") for r in registros}) or [
    "Guía Verificación BPAD (SRS)",
    "RTS 11.02.04:24 (BPADyT)",
    "Ley de Medicamentos (SRS)",
]
secciones_disponibles = ["Todas"] + sorted({r.get("seccion", "General") for r in registros})

# Sidebar de configuración
with st.sidebar:
    st.header("Configuración")
    fuentes = st.multiselect(
        "Fuentes normativas",
        fuentes_disponibles,
        default=fuentes_disponibles[:2],
    )
    secciones = st.multiselect(
        "Área / Bloque",
        secciones_disponibles,
        default=["Todas"],
    )
    tipo_establecimiento = st.selectbox(
        "Tipo de establecimiento",
        ["Farmacia", "Botiquín", "Droguería / Almacén", "Servicio hospitalario"],
    )
    modo = st.radio(
        "Modo de trabajo",
        ["Consulta técnica", "Checklist pre-auditoría", "Generar CAPA"],
    )
    st.divider()
    st.caption(f"Fragmentos indexados: **{len(registros)}**")

# Banner principal
st.markdown(
    """
    <div style="background:linear-gradient(90deg,#0b3d91,#2563eb);color:white;padding:30px;border-radius:12px;text-align:center;margin-bottom:22px;">
        <h1 style="margin:0;font-size:2.2rem;">AgenteSV · BPAD</h1>
        <p style="margin:8px 0 0;font-size:1.05rem;">Inteligencia de apoyo para Buenas Prácticas de Almacenamiento y Dispensación (SRS)</p>
    </div>
    """,
    unsafe_allow_html=True,
)

consulta = st.text_input(
    "¿Qué requisito, área o hallazgo quieres revisar?",
    placeholder="Ej: temperatura refrigerador 2-8 °C, recetas de antibióticos, área de vencidos...",
)

if st.button("INICIAR AUDITORÍA / BÚSQUEDA", type="primary", use_container_width=True):
    if not registros:
        st.error(
            "Aún no existe `index/chunks.jsonl`. Sube los PDFs a `data/pdfs_srs/` y ejecuta `python ingest.py`."
        )
    elif not consulta.strip():
        st.warning("Escribe una consulta o hallazgo para evaluar.")
    else:
        hallazgos = buscar_fragmentos(registros, consulta, fuentes, secciones, top_k=8)
        if not hallazgos:
            st.info("No se encontraron coincidencias en los documentos seleccionados. Prueba con otros términos.")
        else:
            st.success(
                f"Se encontraron **{len(hallazgos)}** fragmentos relevantes para **{tipo_establecimiento}** ({modo})."
            )
            filas_export = []
            for i, h in enumerate(hallazgos, start=1):
                filas_export.append(
                    {
                        "N°": i,
                        "Fuente": h["fuente"],
                        "Documento": h["doc_id"],
                        "Página": h["pagina_inicio"],
                        "Sección": h["seccion"],
                        "Criticidad": h["criticidad"],
                        "Extracto": h["texto"],
                        "Estado": "Por verificar",
                    }
                )
                with st.expander(
                    f"{i}. [{h['fuente']}] pág. {h['pagina_inicio']} · {h['seccion']} · Criticidad: {h['criticidad']}",
                    expanded=(i <= 3),
                ):
                    st.write(h["texto"])
                    if modo == "Generar CAPA":
                        st.markdown(
                            "**Plantilla CAPA sugerida:**\n"
                            "- *Hallazgo observado:* [describir evidencia física/documental]\n"
                            "- *Acción correctiva inmediata:* [acción para subsanar]\n"
                            "- *Responsable / Plazo:* [nombre y fecha]"
                        )

            df = pd.DataFrame(filas_export)
            csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
            st.download_button(
                label="Descargar resultados / checklist (CSV)",
                data=csv_bytes,
                file_name="pre_auditoria_bpad_srs.csv",
                mime="text/csv",
                use_container_width=True,
            )

st.divider()
st.caption("AgenteSV · Hecho en El Salvador — Herramienta de apoyo técnico. Verificar siempre contra la normativa vigente publicada por la SRS.")
