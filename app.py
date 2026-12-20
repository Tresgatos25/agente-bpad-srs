import html
import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from pypdf import PdfReader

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
    matched = [ch for score, ch in scored[:top_k] if score > 0]
    if matched:
        return matched
    filtered = [ch for _, ch in scored]
    return filtered[: min(1, len(filtered))]


def parse_pdf_hallazgos(uploaded_file) -> pd.DataFrame:
    reader = PdfReader(uploaded_file)
    full_text = "\n".join((page.extract_text() or "") for page in reader.pages)
    lines = [ln.strip() for ln in full_text.splitlines() if len(ln.strip()) > 15]

    keywords = [
        "hallazgo", "observación", "observacion", "no cumple", "incumplimiento",
        "falta", "deficiencia", "vencid", "temperatura", "receta", "sin ", "debe ",
    ]
    rows = []
    today_str = datetime.today().strftime("%Y-%m-%d")

    for ln in lines:
        low = ln.lower()
        if any(k in low for k in keywords):
            if any(c in low for c in ["crítico", "critico", "vencid", "refriger", "psicotróp", "estupefac", "antibiót"]):
                crit = "Crítico"
            elif any(c in low for c in ["mayor", "registro", "tarima", "document", "receta"]):
                crit = "Mayor"
            else:
                crit = "Menor"

            rows.append({
                "area": "Por clasificar",
                "hallazgo": ln[:300],
                "criticidad": crit,
                "responsable": "Regente Farmacéutico",
                "evidencia_cierre": "",
                "fecha_inspeccion": today_str,
                "plazo_dias": DEFAULT_PLAZOS[crit],
                "estado": "Pendiente",
            })

    return pd.DataFrame(rows)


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

        raw_plazo = row.get("plazo_dias", DEFAULT_PLAZOS[criticidad])
        try:
            dias_plazo = int(raw_plazo) if pd.notna(raw_plazo) else DEFAULT_PLAZOS[criticidad]
        except (TypeError, ValueError):
            dias_plazo = DEFAULT_PLAZOS[criticidad]

        fecha_limite = fecha_base + timedelta(days=dias_plazo)

        ref = match_chunks(hallazgo, chunks, fuentes, area, top_k=1)
        top_ref = ref[0] if ref else {}
        norma_ref = f"{top_ref.get('fuente', 'Sin coincidencia')} (p. {top_ref.get('pagina_inicio', '-')})"

        area_val = str(row.get("area", "")).strip()
        if not area_val or area_val == "Por clasificar":
            area_val = str(top_ref.get("seccion", "General"))

        records.append({
            "Item": len(records) + 1,
            "Área / Bloque": area_val,
            "Hallazgo": hallazgo,
            "Criticidad": criticidad,
            "Referencia normativa": norma_ref,
            "Acción correctiva / preventiva": f"Corregir causa raíz de '{hallazgo}', documentar evidencia y verificar cierre.",
            "Evidencia de cierre": str(row.get("evidencia_cierre", "")).strip() or "Pendiente de adjuntar",
            "Responsable": responsable,
            "Fecha inspección": fecha_base.isoformat(),
            "Días plazo": dias_plazo,
            "Fecha límite": fecha_limite.isoformat(),
            "Estado": str(row.get("estado", "Pendiente")),
        })
    return pd.DataFrame(records)


def render_printable_html(cron_df: pd.DataFrame, establecimiento: str, nombre_estab: str, regente: str) -> str:
    fecha_emision = datetime.today().strftime("%d/%m/%Y")
    rows_html = ""
    for _, r in cron_df.iterrows():
        crit = str(r["Criticidad"])
        badge_color = "#b91c1c" if crit == "Crítico" else ("#b45309" if crit == "Mayor" else "#15803d")
        rows_html += f"""
        <tr>
            <td style="text-align:center;">{html.escape(str(r['Item']))}</td>
            <td>{html.escape(str(r['Área / Bloque']))}</td>
            <td>{html.escape(str(r['Hallazgo']))}</td>
            <td style="text-align:center;font-weight:bold;color:{badge_color};">{html.escape(crit)}</td>
            <td>{html.escape(str(r['Referencia normativa']))}</td>
            <td>{html.escape(str(r['Acción correctiva / preventiva']))}</td>
            <td>{html.escape(str(r['Evidencia de cierre']))}</td>
            <td>{html.escape(str(r['Responsable']))}</td>
            <td style="text-align:center;">{html.escape(str(r['Fecha límite']))}</td>
            <td style="text-align:center;">{html.escape(str(r['Estado']))}</td>
        </tr>
        """

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Informe CAPA BPAD - {html.escape(nombre_estab)}</title>
<style>
  body {{ font-family: Arial, sans-serif; margin: 24px; color: #1f2937; font-size: 12px; }}
  .header {{ border-bottom: 3px solid #0b57d0; padding-bottom: 10px; margin-bottom: 16px; }}
  .header h1 {{ margin: 0; color: #0b57d0; font-size: 20px; }}
  .meta {{ display: flex; gap: 24px; flex-wrap: wrap; margin-bottom: 16px; background: #f3f4f6; padding: 10px 14px; border-radius: 6px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 11px; }}
  th, td {{ border: 1px solid #d1d5db; padding: 6px; vertical-align: top; text-align: left; }}
  th {{ background: #0b57d0; color: #ffffff; }}
  .firmas {{ display: flex; justify-content: space-between; margin-top: 48px; }}
  .firma-box {{ width: 42%; border-top: 1px solid #374151; text-align: center; padding-top: 6px; }}
  .no-print {{ margin-bottom: 16px; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 12px; }} }}
</style>
</head>
<body>
  <div class="no-print">
    <button onclick="window.print()" style="background:#0b57d0;color:white;border:none;padding:8px 16px;border-radius:6px;cursor:pointer;">Imprimir / Guardar como PDF</button>
  </div>
  <div class="header">
    <h1>Plan de Acciones Correctivas y Preventivas (CAPA) — BPAD</h1>
    <div>AgenteSV · Basado en normativa de la Superintendencia de Regulación Sanitaria (SRS), El Salvador</div>
  </div>
  <div class="meta">
    <div><strong>Establecimiento:</strong> {html.escape(nombre_estab or establecimiento)}</div>
    <div><strong>Tipo:</strong> {html.escape(establecimiento)}</div>
    <div><strong>Regente Farmacéutico:</strong> {html.escape(regente or '________________________')}</div>
    <div><strong>Fecha de emisión:</strong> {fecha_emision}</div>
  </div>
  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Área</th>
        <th>Hallazgo</th>
        <th>Criticidad</th>
        <th>Referencia normativa</th>
        <th>Acción CAPA</th>
        <th>Evidencia de cierre</th>
        <th>Responsable</th>
        <th>Fecha límite</th>
        <th>Estado</th>
      </tr>
    </thead>
    <tbody>
      {rows_html}
    </tbody>
  </table>
  <div class="firmas">
    <div class="firma-box">Firma y Sello<br>Regente Farmacéutico</div>
    <div class="firma-box">Firma y Sello<br>Propietario / Representante Legal</div>
  </div>
</body>
</html>"""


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
            "evidencia_cierre": "Bitácora firmada de 2 lecturas diarias + certificado de calibración",
            "fecha_inspeccion": datetime.today().strftime("%Y-%m-%d"),
            "plazo_dias": 7,
            "estado": "Pendiente",
        },
        {
            "area": "Infraestructura y almacenamiento",
            "hallazgo": "Cajas apoyadas directo en el piso sin tarima",
            "criticidad": "Mayor",
            "responsable": "Auxiliar de bodega",
            "evidencia_cierre": "Fotografía de estibas sobre tarima a >=10 cm del piso y pared",
            "fecha_inspeccion": datetime.today().strftime("%Y-%m-%d"),
            "plazo_dias": 15,
            "estado": "Pendiente",
        },
    ])

if modo == "Inspecciones y Cronograma CAPA":
    st.subheader(f"Registro de inspecciones y cronograma CAPA — {establecimiento}")

    m1, m2 = st.columns(2)
    nombre_estab = m1.text_input("Nombre del establecimiento (para el informe)", value=f"{establecimiento} - Auditoría interna")
    regente_nombre = m2.text_input("Nombre del Regente Farmacéutico", value="Lic. Ricardo Saravia")

    col_up, col_tpl = st.columns([2, 1])
    with col_up:
        uploaded = st.file_uploader("Importar inspección (PDF, CSV o JSONL)", type=["pdf", "csv", "jsonl"])
        if uploaded is not None:
            file_key = f"{uploaded.name}_{uploaded.size}"
            if st.session_state.get("last_uploaded_key") != file_key:
                if uploaded.name.lower().endswith(".pdf"):
                    df_in = parse_pdf_hallazgos(uploaded)
                    if df_in.empty:
                        st.warning("El PDF no tiene texto seleccionable o no se detectaron hallazgos (si es escaneado, transcríbelo o súbelo como CSV).")
                elif uploaded.name.lower().endswith(".csv"):
                    df_in = pd.read_csv(uploaded)
                else:
                    lines = [json.loads(line) for line in uploaded.getvalue().decode("utf-8").splitlines() if line.strip()]
                    df_in = pd.DataFrame(lines)

                if not df_in.empty:
                    if "evidencia_cierre" not in df_in.columns:
                        df_in["evidencia_cierre"] = ""
                    st.session_state.inspecciones_df = df_in
                    st.session_state["last_uploaded_key"] = file_key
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
        evid_h = st.text_input("Evidencia de cierre esperada", placeholder="Ej: Foto de archivo foliado + procedimiento SOP firmado")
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
                    "evidencia_cierre": evid_h.strip(),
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

        d1, d2 = st.columns(2)
        with d1:
            buf = io.StringIO()
            cron_df.to_csv(buf, index=False)
            st.download_button(
                "Descargar cronograma CAPA (CSV)",
                buf.getvalue().encode("utf-8"),
                f"cronograma_capa_{establecimiento.lower()}.csv",
                "text/csv",
                use_container_width=True,
            )
        with d2:
            html_report = render_printable_html(cron_df, establecimiento, nombre_estab, regente_nombre)
            st.download_button(
                "Descargar informe listo para imprimir / PDF (HTML)",
                html_report.encode("utf-8"),
                f"informe_capa_{establecimiento.lower()}.html",
                "text/html",
                use_container_width=True,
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
