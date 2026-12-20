import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="AgenteSV · BPAD", layout="wide")

INDEX_PATH = Path("index/chunks.jsonl")
DEFAULT_PLAZOS = {"Crítico": 7, "Mayor": 15, "Menor": 30}


@st.cache_data
def load_chunks(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-záéíóúñ0-9]+", (text or "").lower()))


def match_chunks(query: str, chunks: list[dict], fuentes: list[str], area: str, top_k: int = 3) -> list[dict]:
    q_tokens = tokenize(query)
    scored = []
    for ch in chunks:
        if fuentes and ch.get("fuente") not in fuentes:
            continue
        if area and area != "Todas" and ch.get("seccion") != area:
            continue
        c_tokens = tokenize(f"{ch.get('seccion', '')} {ch.get('texto', '')} {ch.get('fuente', '')}")
        overlap = len(q_tokens & c_tokens)
        scored.append((overlap, ch))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [ch for score, ch in scored[:top_k] if score > 0] or [ch for _, ch in scored[: min(1, len(scored))]]


def build_cronograma(hallazgos_df: pd.DataFrame, chunks: list[dict], fuentes: list[str], area: str) -> pd.DataFrame:
    records = []
    for idx, row in hallazgos_df.iterrows():
        hallazgo = str(row.get("hallazgo", "")).strip()
        if not hallazgo:
            continue
        criticidad = str(row.get("criticidad", "Mayor")).strip()
        if criticidad not in DEFAULT_PLAZOS:
            criticidad = "Mayor"
        responsable = str(row.get("responsable", "Regente Farmacéutico")).strip() or "Regente Farmacéutico"
        fecha_str = str(row.get("fecha_inspeccion", datetime.today().strftime("%Y-%m-%d"))).strip()
        try:
            fecha_base = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        except ValueError:
            fecha_base = datetime.today().date()

        dias_plazo = int(row.get("plazo_dias", DEFAULT_PLAZOS[criticidad]) or DEFAULT_PLAZOS[criticidad])
        fecha_limite = fecha_base + timedelta(days=dias_plazo)

        ref = match_chunks(hallazgo, chunks, fuentes, area, top_k=1)
        top_ref = ref[0] if ref else {}
        norma_ref = f"{top_ref.get('fuente', 'Sin coincidencia')} (p. {top_ref.get('pagina_inicio', '-')})"

        records.append({
            "Item": idx + 1,
            "Área / Bloque": str(row.get("area", top_ref.get("seccion", "General"))),
            "Hallazgo": hallazgo,
            "Criticidad": criticidad,
            "Referencia normativa": norma_ref,
            "Acción correctiva / preventiva": f"Corregir causa raíz de '{hallazgo}', documentar evidencia y verificar cierre.",
            "Responsable": responsable,
            "Fecha inspección": fecha_base.isoformat(),
            "Días plazo": dias_plazo,
            "Fecha límite": fecha_limite.isoformat(),
            "Estado": str(row.get("estado", "Pendiente")),
        })
    return pd.DataFrame(records)


chunks = load_chunks(INDEX_PATH)

st.sidebar.header("Configuración")
fuentes_disp = sorted({c.get("fuente", "Guía Verificación BPAD (SRS)") for c in chunks}) or ["Guía Verificación BPAD (SRS)"]
fuentes_sel = st.sidebar.multiselect("Fuentes normativas", fuentes_disp, default=fuentes_disp)

areas_disp = ["Todas"] + sorted({c.get("seccion", "General") for c in chunks})
area_sel = st.sidebar.selectbox("Área / Bloque", areas_disp, index=0)

establecimiento = st.sidebar.selectbox("Tipo de establecimiento", ["Farmacia", "Botiquín", "Droguería", "Clínica"], index=0)
modo = st.sidebar.radio(
    "Modo de trabajo",
    ["Consulta técnica", "Checklist pre-auditoría", "Generar CAPA", "Inspecciones y Cronograma CAPA"],
    index=3,
)
st.sidebar.caption(f"Fragmentos indexados: {len(chunks)}")

st.markdown(
    """
    <div style="background:#0b57d0;color:white;padding:24px 28px;border-radius:10px;margin-bottom:18px;">
        <h1 style="margin:0;font-size:34px;">AgenteSV · BPAD</h1>
        <p style="margin:6px 0 0 0;opacity:0.95;">Inteligencia de apoyo para Buenas Prácticas de Almacenamiento y Dispensación (SRS)</p>
    </div>
    """,
    unsafe_allow_html=True,
)

if "inspecciones_df" not in st.session_state:
    st.session_state.inspecciones_df = pd.DataFrame([
        {
            "area": "Cadena de frío y temperatura",
            "hallazgo": "Registro de refrigerador incompleto el fin de semana",
            "criticidad": "Crítico",
            "responsable": "Regente Farmacéutico",
            "fecha_inspeccion": datetime.today().strftime("%Y-%m-%d"),
            "plazo_dias": 7,
            "estado": "Pendiente",
        },
        {
            "area": "Infraestructura y almacenamiento",
            "hallazgo": "Cajas apoyadas directo en el piso sin tarima",
            "criticidad": "Mayor",
            "responsable": "Auxiliar de bodega",
            "fecha_inspeccion": datetime.today().strftime("%Y-%m-%d"),
            "plazo_dias": 15,
            "estado": "Pendiente",
        },
    ])

if modo == "Inspecciones y Cronograma CAPA":
    st.subheader(f"Registro de inspecciones y cronograma CAPA — {establecimiento}")

    col_up, col_tpl = st.columns([2, 1])
    with col_up:
        uploaded = st.file_uploader("Importar inspección (CSV o JSONL)", type=["csv", "jsonl"])
        if uploaded is not None:
            if uploaded.name.endswith(".csv"):
                df_in = pd.read_csv(uploaded)
            else:
                lines = [json.loads(line) for line in uploaded.getvalue().decode("utf-8").splitlines() if line.strip()]
                df_in = pd.DataFrame(lines)
            if not df_in.empty:
                st.session_state.inspecciones_df = df_in
                st.success(f"Se cargaron {len(df_in)} hallazgos desde {uploaded.name}.")
    with col_tpl:
        plantilla = st.session_state.inspecciones_df.to_csv(index=False).encode("utf-8")
        st.download_button("Descargar plantilla CSV", plantilla, "plantilla_inspeccion_bpad.csv", "text/csv")

    with st.form("agregar_hallazgo", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        area_h = c1.text_input("Área / Bloque", placeholder="Ej: Dispensación y antibióticos")
        crit_h = c2.selectbox("Criticidad", ["Crítico", "Mayor", "Menor"], index=1)
        resp_h = c3.text_input("Responsable", value="Regente Farmacéutico")
        desc_h = st.text_area("Hallazgo observado", placeholder="Ej: Recetas de antibióticos sin foliar ni archivar por periodo requerido.")
        c4, c5 = st.columns(2)
        fecha_h = c4.date_input("Fecha de inspección", value=datetime.today().date())
        plazo_h = c5.number_input("Plazo (días)", min_value=1, max_value=180, value=DEFAULT_PLAZOS[crit_h])
        if st.form_submit_button("Agregar hallazgo a la inspección"):
            if desc_h.strip():
                nuevo = pd.DataFrame([{
                    "area": area_h.strip() or "General",
                    "hallazgo": desc_h.strip(),
                    "criticidad": crit_h,
                    "responsable": resp_h.strip() or "Regente Farmacéutico",
                    "fecha_inspeccion": fecha_h.isoformat(),
                    "plazo_dias": int(plazo_h),
                    "estado": "Pendiente",
                }])
                st.session_state.inspecciones_df = pd.concat([st.session_state.inspecciones_df, nuevo], ignore_index=True)
                st.rerun()

    st.markdown("**Hallazgos de la inspección (editable en tabla):**")
    edited_df = st.data_editor(
        st.session_state.inspecciones_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "criticidad": st.column_config.SelectboxColumn("Criticidad", options=["Crítico", "Mayor", "Menor"]),
            "estado": st.column_config.SelectboxColumn("Estado", options=["Pendiente", "En proceso", "Cerrado"]),
        },
    )
    st.session_state.inspecciones_df = edited_df

    if st.button("GENERAR CRONOGRAMA CAPA", type="primary", use_container_width=True):
        cronograma_df = build_cronograma(edited_df, chunks, fuentes_sel, area_sel)
        if cronograma_df.empty:
            st.warning("Agrega al menos un hallazgo con descripción para generar el cronograma.")
        else:
            st.session_state["cronograma_capa"] = cronograma_df

    if "cronograma_capa" in st.session_state and not st.session_state["cronograma_capa"].empty:
        cron_df = st.session_state["cronograma_capa"]
        st.markdown("### Cronograma de actividades y cierre CAPA")
        st.dataframe(cron_df, use_container_width=True)

        buf = io.StringIO()
        cron_df.to_csv(buf, index=False)
        st.download_button(
            "Descargar cronograma CAPA (CSV)",
            buf.getvalue().encode("utf-8"),
            f"cronograma_capa_{establecimiento.lower()}.csv",
            "text/csv",
        )
else:
    query = st.text_input(
        "¿Qué requisito, área o hallazgo quieres revisar?",
        placeholder="Ej: temperatura refrigerador 2-8 °C, recetas de antibióticos, área de vencidos...",
    )
    if st.button("INICIAR AUDITORÍA / BÚSQUEDA", type="primary", use_container_width=True):
        resultados = match_chunks(query, chunks, fuentes_sel, area_sel, top_k=5)
        if not resultados:
            st.info("No hay fragmentos en `index/chunks.jsonl` que coincidan con el filtro actual.")
        else:
            df_res = pd.DataFrame(resultados)
            st.dataframe(df_res, use_container_width=True)
            st.download_button(
                "Descargar resultados (CSV)",
                df_res.to_csv(index=False).encode("utf-8"),
                "resultados_bpad.csv",
                "text/csv",
            )

st.caption("AgenteSV · Hecho en El Salvador — Herramienta de apoyo técnico. Verificar siempre contra la normativa vigente publicada por la SRS.")
