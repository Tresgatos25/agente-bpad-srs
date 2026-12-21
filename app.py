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

AREA_RULES = [
    (
        "Dispensación y antibióticos",
        "POE-BPAD-02",
        ["antibiót", "antibiot", "receta", "libro de antib", "dispens"],
        "Guía Verificación BPAD (SRS) / Ley de Medicamentos",
        "Auditar archivo y foliado de recetas, capacitar al personal en dispensación y verificar registro completo en libro/bitácora.",
        "Archivo foliado de recetas (FOR-BPAD-02A) + acta de conciliación mensual (FOR-BPAD-02B).",
    ),
    (
        "Cadena de frío y temperatura",
        "POE-BPAD-01",
        ["temperat", "refriger", "calibr", "termómet", "termomet", "2 a 8", "2-8", "cadena de frío", "bodega donde se tomaran"],
        "Guía Verificación BPAD (SRS) · Sec. 2.31-2.33 / RTS 11.02.04:24",
        "Restablecer control térmico (2-8 °C donde aplique), verificar calibración del equipo y estandarizar registros diarios (mín. 2 lecturas/día).",
        "Bitácora térmica completa (FOR-BPAD-01A) + registro de desviación CAPA (FOR-BPAD-01B).",
    ),
    (
        "Vencidos, cuarentena y devoluciones",
        "POE-BPAD-03",
        ["vencid", "cuarenten", "devolu", "avería", "averia", "rechaz", "deterior", "compra errónea"],
        "Guía Verificación BPAD (SRS) · Sec. 2.6 y 6.2 / RTS 11.02.04:24",
        "Segregar físicamente productos vencidos, dañados o en devolución, actualizar el POE de bajas/devoluciones y bloquear su venta en sistema.",
        "Registro de segregación y devoluciones (FOR-BPAD-03A) + acta de cierre de baja (FOR-BPAD-03B).",
    ),
    (
        "Medicamentos controlados",
        "POE-BPAD-02",
        ["psicotróp", "psicotrop", "estupefac", "controlad", "bajo llave"],
        "Guía Verificación BPAD (SRS) · Sec. 4.3-4.4 / RTS 11.02.04:24",
        "Restringir el acceso físico bajo llave/resguardo del regente y conciliar existencias con facturas y libros de control.",
        "Conciliación de inventario firmada + respaldo de facturas + evidencia de resguardo.",
    ),
    (
        "Infraestructura, higiene y personal",
        "POE-BPAD-04",
        ["higiene", "seguridad", "tarima", "estant", "limpiez", "ventil", "piso", "pared", "uniforme", "personal"],
        "Guía Verificación BPAD (SRS) · Sec. 2.1-2.17 / RTS 11.02.04:24",
        "Corregir condiciones locativas o de estiba (separación mínima de 10 cm cuando aplique) y reforzar medidas de higiene del personal.",
        "Lista de limpieza y estiba (FOR-BPAD-04A) + verificación de evidencia CAPA (FOR-BPAD-04B).",
    ),
]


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


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def classify_area_and_capa(text: str) -> tuple[str, str, str, str, str]:
    low = normalize_text(text)
    for area, poe_code, keywords, ref, accion, evidencia in AREA_RULES:
        if any(k in low for k in keywords):
            return area, poe_code, ref, accion, evidencia
    return (
        "Documentación y gestión BPAD",
        "POE-BPAD-04",
        "Guía Verificación BPAD (SRS) / RTS 11.02.04:24",
        "Revisar el requisito observado, documentar causa raíz y actualizar el POE correspondiente.",
        "Hoja de verificación de evidencia CAPA (FOR-BPAD-04B) + POE/registro actualizado.",
    )


def tokenize(text: str) -> set[str]:
    return set(re.findall(r"[a-záéíóúñ0-9]+", normalize_text(text)))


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
    raw_lines = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        for ln in txt.splitlines():
            clean = re.sub(r"\s+", " ", ln).strip()
            if len(clean) >= 18:
                raw_lines.append(clean)

    merged = []
    for ln in raw_lines:
        if (
            merged
            and not re.match(r"^(\d+(\.\d+)?[\).\s]|hallazgo|observaci[oó]n)", ln.lower())
            and not merged[-1].endswith((".", ":", ";"))
            and len(merged[-1]) < 140
        ):
            merged[-1] = f"{merged[-1]} {ln}"
        else:
            merged.append(ln)

    keywords = [
        "hallazgo", "observación", "observacion", "no cumple", "incumplimiento",
        "falta", "deficiencia", "vencid", "temperatura", "receta", "libro",
        "devolu", "cuarenten", "higiene", "seguridad", "procedimiento", "archivo",
    ]
    seen = set()
    rows = []
    today_str = datetime.today().strftime("%Y-%m-%d")

    for ln in merged:
        key = re.sub(r"[^a-záéíóúñ0-9]+", "", normalize_text(ln))[:120]
        if not key or key in seen:
            continue
        if any(k in normalize_text(ln) for k in keywords):
            seen.add(key)
            area, poe_code, _, _, evidencia = classify_area_and_capa(ln)
            low = normalize_text(ln)
            if any(c in low for c in ["crítico", "critico", "vencid", "refriger", "psicotróp", "psicotrop", "estupefac", "antibiót", "antibiot"]):
                crit = "Crítico"
            elif any(c in low for c in ["mayor", "registro", "tarima", "document", "receta", "libro", "devolu"]):
                crit = "Mayor"
            else:
                crit = "Menor"

            rows.append({
                "area": area,
                "codigo_poe": poe_code,
                "hallazgo": ln[:280],
                "criticidad": crit,
                "responsable": "Regente Farmacéutico",
                "evidencia_cierre": evidencia,
                "fecha_inspeccion": today_str,
                "plazo_dias": DEFAULT_PLAZOS[crit],
                "estado": "Pendiente",
            })

    return pd.DataFrame(rows)


def build_cronograma(hallazgos_df: pd.DataFrame, chunks: list[dict], fuentes: list[str], area: str) -> pd.DataFrame:
    records = []
    seen_hallazgos = set()

    for _, row in hallazgos_df.iterrows():
        hallazgo = re.sub(r"\s+", " ", str(row.get("hallazgo", "")).strip())
        if not hallazgo:
            continue
        dedup_key = re.sub(r"[^a-záéíóúñ0-9]+", "", normalize_text(hallazgo))[:120]
        if dedup_key in seen_hallazgos:
            continue
        seen_hallazgos.add(dedup_key)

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

        area_rule, poe_rule, ref_rule, accion_rule, evidencia_rule = classify_area_and_capa(hallazgo)
        area_row = str(row.get("area", "")).strip()
        area_final = area_row if area_row and area_row != "Por clasificar" else area_rule

        poe_row = str(row.get("codigo_poe", "")).strip()
        poe_final = poe_row if poe_row else poe_rule

        ref_chunks = match_chunks(hallazgo, chunks, fuentes, "Todas", top_k=1)
        if ref_chunks and normalize_text(ref_chunks[0].get("seccion", "")) in normalize_text(area_final):
            top_ref = ref_chunks[0]
            norma_ref = f"{top_ref.get('fuente', ref_rule)} (p. {top_ref.get('pagina_inicio', '-')})"
        else:
            norma_ref = ref_rule

        evidencia_row = str(row.get("evidencia_cierre", "")).strip()
        evidencia_final = evidencia_row if evidencia_row and evidencia_row != "Pendiente de adjuntar" else evidencia_rule

        records.append({
            "Item": len(records) + 1,
            "Área / Bloque": area_final,
            "Código POE": poe_final,
            "Hallazgo": hallazgo,
            "Criticidad": criticidad,
            "Referencia normativa": norma_ref,
            "Acción correctiva / preventiva": accion_rule,
            "Evidencia de cierre": evidencia_final,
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
            <td style="text-align:center;font-weight:bold;">{html.escape(str(r['Código POE']))}</td>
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
    <div>AgenteSV · Referencia orientativa basada en SRS / RTS 11.02.04:24 (El Salvador)</div>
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
        <th>Código POE</th>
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
            "codigo_poe": "POE-BPAD-01",
            "hallazgo": "Registro de refrigerador incompleto el fin de semana",
            "criticidad": "Crítico",
            "responsable": "Regente Farmacéutico",
            "evidencia_cierre": "Bitácora térmica completa (FOR-BPAD-01A) + registro de desviación CAPA (FOR-BPAD-01B).",
            "fecha_inspeccion": datetime.today().strftime("%Y-%m-%d"),
            "plazo_dias": 7,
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
                        st.warning("El PDF no tiene texto seleccionable o no se detectaron hallazgos.")
                elif uploaded.name.lower().endswith(".csv"):
                    df_in = pd.read_csv(uploaded)
                else:
                    lines = [json.loads(line) for line in uploaded.getvalue().decode("utf-8").splitlines() if line.strip()]
                    df_in = pd.DataFrame(lines)

                if not df_in.empty:
                    if "evidencia_cierre" not in df_in.columns:
                        df_in["evidencia_cierre"] = ""
                    if "codigo_poe" not in df_in.columns:
                        df_in["codigo_poe"] = df_in["hallazgo"].apply(lambda x: classify_area_and_capa(str(x))[1])
                    st.session_state.inspecciones_df = df_in
                    st.session_state["last_uploaded_key"] = file_key
                    st.success(f"Se cargaron {len(df_in)} hallazgos depurados desde {uploaded.name}.")
    with col_tpl:
        plantilla = st.session_state.inspecciones_df.to_csv(index=False).encode("utf-8")
        st.download_button("Descargar plantilla CSV", plantilla, "plantilla_inspeccion_bpad.csv", "text/csv")

    with st.form("agregar_hallazgo", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        area_h = c1.text_input("Área / Bloque", placeholder="Ej: Dispensación y antibióticos")
        crit_h = c2.selectbox("Criticidad", ["Crítico", "Mayor", "Menor"], index=1)
        resp_h = c3.text_input("Responsable", value="Regente Farmacéutico")
        desc_h = st.text_area("Hallazgo observado", placeholder="Ej: Recetas de antibióticos sin foliar ni archivar.")
        evid_h = st.text_input("Evidencia de cierre esperada", placeholder="Ej: Archivo foliado + bitácora verificada")
        c4, c5 = st.columns(2)
        fecha_h = c4.date_input("Fecha de inspección", value=datetime.today().date())
        plazo_h = c5.number_input("Plazo (días)", min_value=1, max_value=180, value=DEFAULT_PLAZOS[crit_h])
        if st.form_submit_button("Agregar hallazgo a la inspección"):
            if desc_h.strip():
                area_auto, poe_auto, _, _, evid_auto = classify_area_and_capa(desc_h)
                nuevo = pd.DataFrame([{
                    "area": area_h.strip() or area_auto,
                    "codigo_poe": poe_auto,
                    "hallazgo": desc_h.strip(),
                    "criticidad": crit_h,
                    "responsable": resp_h.strip() or "Regente Farmacéutico",
                    "evidencia_cierre": evid_h.strip() or evid_auto,
                    "fecha_inspeccion": fecha_h.isoformat(),
                    "plazo_dias": int(plazo_h),
                    "estado": "Pendiente",
                }])
                st.session_state.inspecciones_df = pd.concat([st.session_state.inspecciones_df, nuevo], ignore_index=True)
                st.rerun()

    edited_df = st.data_editor(
        st.session_state.inspecciones_df,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "codigo_poe": st.column_config.SelectboxColumn(
                "Código POE",
                options=["POE-BPAD-01", "POE-BPAD-02", "POE-BPAD-03", "POE-BPAD-04"],
            ),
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

st.caption("AgenteSV · Hecho en El Salvador — Referencia orientativa; cotejar siempre con la Guía BPAD vigente de la SRS y RTS 11.02.04:24.")
