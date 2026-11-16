#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generador del Dashboard Analítico Interactivo y Autocontenido del Módulo NER (1929-1939).

A partir de una lista de términos o entidades clave (por ejemplo: Roca-Runciman,
frigoríficos, control de cambios, Banco Central, Junta Nacional de Carnes):
1. Normaliza las palabras buscadas y explora las 64.636 intervenciones parlamentarias.
2. Vincula cada intervención con su año, fecha exacta, sesión parlamentaria, archivo PDF
   de origen, número de página, cámara, provincia, partido político, orador y la ley
   específica que se está tratando en ese debate.
3. Genera un archivo HTML 100% autocontenido (sin dependencias externas de red ni CDNs)
   con selectores desplegables de selección múltiple, filtro desplegable de rango de fechas
   (inicio-fin) y cinco apartados interactivos sincronizados.
"""

import os
import sys
import re
import json
import argparse
from collections import Counter
from typing import Dict, List, Optional, Tuple
import pandas as pd

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Directorios del proyecto
DIR_ACTUAL = os.path.dirname(os.path.abspath(__file__))
DIR_GRAFICOS = os.path.join(DIR_ACTUAL, "graficos")
os.makedirs(DIR_GRAFICOS, exist_ok=True)

RUTA_PADRE = os.path.abspath(os.path.join(DIR_ACTUAL, ".."))
if RUTA_PADRE not in sys.path:
    sys.path.insert(0, RUTA_PADRE)
RUTA_DB = os.path.abspath(os.path.join(RUTA_PADRE, "base_de_datos"))
if RUTA_DB not in sys.path:
    sys.path.insert(0, RUTA_DB)
if DIR_ACTUAL not in sys.path:
    sys.path.insert(0, DIR_ACTUAL)

from bancas_diputados import (
    BANCAS_DIPUTADOS_HISTORICAS,
    TOTAL_BANCAS_DIPUTADOS,
    BANCAS_SENADORES_POR_PROVINCIA,
    cargar_datos_intervenciones,
    normalizar_texto_busqueda,
    construir_patron_termino_normalizado,
    limpiar_etiqueta_ley,
)


# Lista de términos por defecto sobre política comercial y regulación económica (1929-1939)
PALABRAS_DEFAULT_COMERCIO_EXTERIOR: List[str] = [
    "Roca-Runciman",
    "Convenio de Londres",
    "Ley 11.693",
    "Misión Roca",
    "Chilled beef",
    "Frigorífico",
    "Junta Nacional de Carnes",
    "Ley 11.747",
    "Control de cambios",
    "Conferencia de Ottawa",
    "Coordinación de transportes",
    "Comprar a quien nos compra",
    "Banco Central",
]

# Catálogo de entidades nombradas (NER) agrupadas por dimensión analítica
CATALOGO_ENTIDADES_MEMORIA: List[Tuple[str, str, List[str]]] = [
    # Instituciones económicas oficiales y corporativas
    ("Banco Central (BCRA)", "Instituciones económicas", ["banco central", "bcra"]),
    ("Junta Nacional de Carnes", "Instituciones económicas", ["junta nacional de carnes", "junta de carnes"]),
    ("Junta Reguladora de Granos", "Instituciones económicas", ["junta reguladora de granos", "junta de granos"]),
    ("Junta Reguladora de Vinos", "Instituciones económicas", ["junta reguladora de vinos", "junta de vinos"]),
    ("Junta Nacional del Algodón", "Instituciones económicas", ["junta nacional del algodon", "junta del algodon"]),
    ("Comisión de Control de Cambios", "Instituciones económicas", ["control de cambios", "comision de control de cambios"]),
    ("Caja de Conversión", "Instituciones económicas", ["caja de conversion"]),
    ("Banco de la Nación Argentina", "Instituciones económicas", ["banco de la nacion"]),
    ("Corporación Argentina de Productores (CAP)", "Instituciones económicas", ["corporacion argentina de productores", "corporacion de productores de carnes"]),
    ("Sociedad Rural Argentina (SRA)", "Instituciones económicas", ["sociedad rural", "sra"]),
    ("Unión Industrial Argentina (UIA)", "Instituciones económicas", ["union industrial", "uia"]),
    ("Federación Agraria Argentina (FAA)", "Instituciones económicas", ["federacion agraria"]),
    ("Bolsa de Comercio", "Instituciones económicas", ["bolsa de comercio"]),
    ("Bolsa de Cereales", "Instituciones económicas", ["bolsa de cereales"]),
    ("Cámara Argentina de Comercio", "Instituciones económicas", ["camara argentina de comercio", "camara de comercio"]),
    ("CARBAP", "Instituciones económicas", ["carbap", "confederacion de asociaciones rurales"]),
    ("YPF", "Instituciones económicas", ["yacimientos petroliferos fiscales", "ypf"]),
    ("Frigoríficos Extranjeros (Swift / Anglo / Armour)", "Instituciones económicas", ["swift", "armour", "frigorifico anglo", "smithfield", "wilson"]),
    # Unidades políticas extranjeras
    ("Gran Bretaña / Reino Unido", "Unidades políticas extranjeras", ["gran bretana", "reino unido", "inglaterra", "imperio britanico"]),
    ("Estados Unidos", "Unidades políticas extranjeras", ["estados unidos", "norteamerica"]),
    ("Alemania", "Unidades políticas extranjeras", ["alemania"]),
    ("Italia", "Unidades políticas extranjeras", ["italia"]),
    ("Brasil", "Unidades políticas extranjeras", ["brasil"]),
    ("Sociedad de las Naciones", "Unidades políticas extranjeras", ["sociedad de las naciones", "liga de las naciones", "liga de naciones"]),
    # Tratados y fenómenos económicos internacionales
    ("Pacto Roca-Runciman / Convenio de Londres", "Tratados y fenómenos económicos", ["roca runciman", "convenio de londres", "tratado de londres", "ley 11693", "mision roca"]),
    ("Conferencia Imperial de Ottawa", "Tratados y fenómenos económicos", ["ottawa", "preferencia imperial"]),
    ("Gran Depresión / Crisis Mundial", "Tratados y fenómenos económicos", ["gran depresion", "crisis mundial", "wall street"]),
]

_PATRONES_ENTIDADES_MEMORIA = [
    (
        nom_can,
        cat_can,
        re.compile(
            r"\b(?:" + "|".join(re.escape(normalizar_texto_busqueda(v)) for v in variantes) + r")\b"
        ),
    )
    for nom_can, cat_can, variantes in CATALOGO_ENTIDADES_MEMORIA
]


def normalizar_lista_palabras(lista_palabras: List[str]) -> List[Dict[str, str]]:
    """
    Depura y normaliza la lista de palabras o frases a buscar en el corpus.
    """
    resultado = []
    vistos = set()

    for item in lista_palabras:
        if not item or not str(item).strip():
            continue
        etiqueta = re.sub(r"\s+", " ", str(item).strip())
        norm = normalizar_texto_busqueda(etiqueta)
        if not norm or norm in vistos:
            continue
        vistos.add(norm)
        resultado.append({
            "etiqueta": etiqueta,
            "normalizado": norm,
            "patron": construir_patron_termino_normalizado(norm, permitir_plural=True),
        })

    return resultado


def _extraer_ventana_contexto(
    texto_original: str,
    terminos_etiquetas: List[str],
    max_chars: int = 900
) -> str:
    """
    Extrae un fragmento amplio del discurso original centrado en la primera aparición
    de los términos buscados.
    """
    texto_limpio = re.sub(r"\s+", " ", str(texto_original or "").strip())
    if len(texto_limpio) <= max_chars:
        return texto_limpio

    pos_match = -1
    for etq in terminos_etiquetas:
        tokens = [t for t in normalizar_texto_busqueda(etq).split() if len(t) >= 3]
        if not tokens:
            continue
        tok_pat = []
        for tk in tokens:
            chars_flex = []
            for ch in tk:
                if ch == "a":
                    chars_flex.append("[aáàä]")
                elif ch == "e":
                    chars_flex.append("[eéèë]")
                elif ch == "i":
                    chars_flex.append("[iíìï]")
                elif ch == "o":
                    chars_flex.append("[oóòö]")
                elif ch == "u":
                    chars_flex.append("[uúùü]")
                elif ch == "n":
                    chars_flex.append("[nñ]")
                else:
                    chars_flex.append(re.escape(ch))
            tok_pat.append("".join(chars_flex))
        rx = re.compile(r"[\s\.\-\–\—\/]+".join(tok_pat), re.I)
        m = rx.search(texto_limpio)
        if m:
            pos_match = m.start()
            break

    if pos_match == -1:
        return texto_limpio[:max_chars].rsplit(" ", 1)[0] + "…"

    mitad = max_chars // 2
    inicio = max(0, pos_match - mitad)
    fin = min(len(texto_limpio), inicio + max_chars)
    if fin == len(texto_limpio):
        inicio = max(0, fin - max_chars)

    fragmento = texto_limpio[inicio:fin]
    if inicio > 0:
        fragmento = "…" + fragmento.split(" ", 1)[-1]
    if fin < len(texto_limpio):
        fragmento = fragmento.rsplit(" ", 1)[0] + "…"
    return fragmento


def _clasificar_actor_no_identificado(txt_norm: str) -> Tuple[str, str, str]:
    """
    Cuando una intervención figura sin legislador individual asignado, distingue si
    corresponde a un Mensaje/Ministro del Poder Ejecutivo o a Secretaría/Presidencia.
    """
    indicadores_pe = (
        "poder ejecutivo",
        "ministro de hacienda",
        "ministro de agricultura",
        "ministro de relaciones exteriores",
        "ministro de obras publicas",
        "ministro del interior",
        "al honorable congreso",
        "mensaje del poder ejecutivo",
        "dios guarde a vuestra honorabilidad",
    )
    for ind in indicadores_pe:
        if ind in txt_norm:
            return (
                "Poder Ejecutivo / Ministerio",
                "Poder Ejecutivo Nacional",
                "Gabinete Nacional",
            )
    return (
        "Presidencia / Secretaría Parlamentaria",
        "Autoridad de Cámara / Secretaría",
        "Institucional (Recinto)",
    )


def procesar_intervenciones_por_palabras(
    df: pd.DataFrame,
    lista_palabras: List[str],
    max_caracteres_extracto: int = 900
) -> Dict:
    """
    Filtra y analiza el DataFrame enriquecido de intervenciones a partir de `lista_palabras`.
    Devuelve la estructura completa de intervenciones, leyes tratadas, sesiones, provincias,
    partidos y entidades NER lista para renderizar en el dashboard autocontenido.
    """
    terminos_info = normalizar_lista_palabras(lista_palabras)
    if not terminos_info:
        raise ValueError("La lista de palabras recibida está vacía o no contiene términos válidos.")

    if "texto_normalizado" not in df.columns:
        df = df.copy()
        df["texto_normalizado"] = df["texto_final"].apply(normalizar_texto_busqueda)

    print(f"[+] Buscando {len(terminos_info)} términos normalizados sobre {len(df):,d} intervenciones...")

    registros_dashboard = []
    frecuencia_terminos_global = Counter()
    menciones_terminos_global = Counter()

    for row in df.itertuples(index=False):
        txt_norm = getattr(row, "texto_normalizado", "") or ""
        if not txt_norm:
            continue

        terminos_hallados = []
        menciones_en_discurso = {}

        for t_item in terminos_info:
            pat = t_item["patron"]
            coincidencias = pat.findall(txt_norm)
            if coincidencias:
                etq = t_item["etiqueta"]
                cant_menc = len(coincidencias)
                terminos_hallados.append(etq)
                menciones_en_discurso[etq] = cant_menc
                frecuencia_terminos_global[etq] += 1
                menciones_terminos_global[etq] += cant_menc

        if not terminos_hallados:
            continue

        txt_orig = getattr(row, "texto_final", "") or ""
        extracto = _extraer_ventana_contexto(txt_orig, terminos_hallados, max_chars=max_caracteres_extracto)

        entidades_limpias = []
        for nom_e, cat_e, rx_e in _PATRONES_ENTIDADES_MEMORIA:
            hits_e = rx_e.findall(txt_norm)
            if hits_e:
                entidades_limpias.append({"e": nom_e, "c": cat_e, "f": len(hits_e)})

        # Limpiar y verificar leyes asociadas a la intervención
        raw_leyes = getattr(row, "leyes_filtro", None)
        if isinstance(raw_leyes, list) and raw_leyes:
            leyes_limpias = []
            for l_item in raw_leyes:
                lc = limpiar_etiqueta_ley(l_item)
                if lc and lc not in leyes_limpias:
                    leyes_limpias.append(lc)
        else:
            lc = limpiar_etiqueta_ley(getattr(row, "ley_tratada", "Debate general / Sin ley específica"))
            leyes_limpias = [lc]

        ley_principal = leyes_limpias[0] if leyes_limpias else "Debate general / Sin ley específica"

        # Datos de sesión, fecha y archivo
        fecha_str = str(getattr(row, "fecha_sesion", getattr(row, "fecha", "")))
        anio_int = int(getattr(row, "anio"))
        camara_str = str(getattr(row, "camara", "Diputados"))
        sesion_unica = str(getattr(row, "sesion_label", f"Sesión #{getattr(row, 'id_sesion', '')}"))
        sesion_corta = str(getattr(row, "sesion_corta", sesion_unica.split(" · ")[0]))
        archivo_str = str(getattr(row, "archivo_sesion", "Sin archivo"))
        pag_int = int(getattr(row, "nro_pagina", 1) or 1)

        # Datos de orador, partido y provincia
        parl_str = str(getattr(row, "nombre_parl", "No Identificado"))
        partido_str = str(getattr(row, "partido", "No Identificado"))
        prov_str = str(getattr(row, "provincia", "No Identificada"))
        rol_str = str(getattr(row, "rol", "Legislador"))

        if "NO IDENTIFICADO" in parl_str.upper() or parl_str == "No Identificado":
            parl_str, partido_str, prov_str = _clasificar_actor_no_identificado(txt_norm)

        registros_dashboard.append({
            "id": int(getattr(row, "id_intervencion")),
            "anio": anio_int,
            "fecha": fecha_str,
            "sesion": sesion_unica,
            "sesion_corta": sesion_corta,
            "archivo": archivo_str,
            "pag": pag_int,
            "camara": camara_str,
            "prov": prov_str,
            "parl": parl_str,
            "partido": partido_str,
            "rol": rol_str,
            "ley": ley_principal,
            "leyes": leyes_limpias,
            "pals": int(getattr(row, "num_palabras", 0) or 0),
            "terminos": terminos_hallados,
            "menciones": menciones_en_discurso,
            "ner": entidades_limpias,
            "texto": extracto,
        })

    # Orden cronológico por fecha, página e ID
    registros_dashboard.sort(key=lambda r: (r["fecha"], r["pag"], r["id"]))

    resumen_terminos = [
        {
            "etiqueta": t["etiqueta"],
            "normalizado": t["normalizado"],
            "intervenciones": int(frecuencia_terminos_global.get(t["etiqueta"], 0)),
            "menciones": int(menciones_terminos_global.get(t["etiqueta"], 0)),
        }
        for t in terminos_info
    ]
    resumen_terminos.sort(key=lambda x: (x["intervenciones"], x["menciones"]), reverse=True)

    print(f"    -> {len(registros_dashboard):,d} intervenciones coincidentes encontradas.")

    return {
        "total_corpus_3nf": int(len(df)),
        "terminos_buscados": resumen_terminos,
        "bancas_diputados": BANCAS_DIPUTADOS_HISTORICAS,
        "total_bancas_diputados": TOTAL_BANCAS_DIPUTADOS,
        "bancas_senadores_por_prov": BANCAS_SENADORES_POR_PROVINCIA,
        "intervenciones": registros_dashboard,
    }


def construir_html_dashboard_estandarizado(
    datos_dashboard: Dict,
    titulo_dashboard: str = "Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y NER",
    subtitulo_dashboard: Optional[str] = None,
) -> str:
    """
    Construye el documento HTML interactivo 100% autocontenido (CSS y JS embebidos, sin CDNs externos).
    Incluye:
    - Selectores desplegables de selección múltiple (checkboxes + buscador interno) para:
      Año, Provincia, Partido Político, Ley Tratada, Sesión, Archivo PDF, Cámara, Término y Entidad NER.
    - Desplegable de Fecha de la Sesión por rango (Inicio – Fin) con selectores de calendario y atajos históricos.
    - Cinco apartados dinámicos sincronizados y visor de ficha documental.
    """
    if not subtitulo_dashboard:
        lista_etq = [t["etiqueta"] for t in datos_dashboard["terminos_buscados"]]
        muestra_etq = ", ".join(lista_etq[:8]) + (f" (+{len(lista_etq) - 8} más)" if len(lista_etq) > 8 else "")
        subtitulo_dashboard = (
            f"Análisis interactivo sobre {datos_dashboard['total_corpus_3nf']:,d} intervenciones del Congreso Nacional "
            f"(1929–1939) · Conceptos analizados: {muestra_etq}"
        ).replace(",", ".")

    payload_js = json.dumps(datos_dashboard, ensure_ascii=False)

    return f'''<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{titulo_dashboard}</title>
  <style>
    :root {{
      --bg-page: #f1f5f9;
      --bg-card: #ffffff;
      --bg-subtle: #f8fafc;
      --bg-muted: #e2e8f0;
      --border: #cbd5e1;
      --border-light: #e2e8f0;
      --text-main: #0f172a;
      --text-secondary: #334155;
      --text-muted: #64748b;
      --primary: #1e3a8a;
      --primary-hover: #172554;
      --primary-light: #eff6ff;
      --primary-border: #bfdbfe;
      --dip-bg: #eff6ff;
      --dip-text: #1e40af;
      --dip-border: #bfdbfe;
      --sen-bg: #ecfdf5;
      --sen-text: #065f46;
      --sen-border: #a7f3d0;
      --law-bg: #eef2ff;
      --law-text: #3730a3;
      --law-border: #c7d2fe;
      --term-bg: #fef9c3;
      --term-text: #854d0e;
      --term-border: #fde047;
      --accent-purple: #581c87;
      --radius-lg: 12px;
      --radius-md: 8px;
      --radius-sm: 5px;
      --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
      --shadow-md: 0 4px 12px rgba(15, 23, 42, 0.08);
      --shadow-pop: 0 10px 25px -5px rgba(15, 23, 42, 0.18), 0 8px 10px -6px rgba(15, 23, 42, 0.1);
    }}

    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}

    body {{
      background-color: var(--bg-page);
      color: var(--text-main);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      font-size: 13px;
      line-height: 1.45;
      padding: 16px;
    }}

    .container {{
      max-width: 1440px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }}

    .hidden {{
      display: none !important;
    }}

    .tab-stack {{
      display: flex;
      flex-direction: column;
      gap: 14px;
    }}

    /* Cabecera principal */
    .header-card {{
      background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
      color: #ffffff;
      border-radius: var(--radius-lg);
      padding: 18px 22px;
      box-shadow: var(--shadow-md);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
    }}

    .header-tag {{
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      background: rgba(255, 255, 255, 0.14);
      color: #e0f2fe;
      padding: 3px 10px;
      border-radius: 4px;
      margin-bottom: 6px;
      border: 1px solid rgba(255, 255, 255, 0.2);
    }}

    .header-title {{
      font-size: 20px;
      font-weight: 800;
      letter-spacing: -0.01em;
      color: #ffffff;
      margin-bottom: 4px;
    }}

    .header-subtitle {{
      font-size: 12px;
      color: #cbd5e1;
      max-width: 920px;
    }}

    .header-actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }}

    .btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      font-size: 12px;
      font-weight: 600;
      padding: 7px 13px;
      border-radius: var(--radius-md);
      border: 1px solid transparent;
      cursor: pointer;
      transition: all 0.15s ease;
      text-decoration: none;
      white-space: nowrap;
    }}

    .btn-light {{
      background: rgba(255, 255, 255, 0.12);
      color: #ffffff;
      border-color: rgba(255, 255, 255, 0.28);
    }}

    .btn-light:hover {{
      background: rgba(255, 255, 255, 0.22);
    }}

    .btn-primary {{
      background: #2563eb;
      color: #ffffff;
      border-color: #3b82f6;
    }}

    .btn-primary:hover {{
      background: #1d4ed8;
    }}

    .btn-secondary {{
      background: #ffffff;
      color: var(--text-secondary);
      border-color: var(--border);
    }}

    .btn-secondary:hover:not(:disabled) {{
      background: var(--bg-subtle);
      border-color: #94a3b8;
    }}

    .btn-secondary:disabled {{
      opacity: 0.45;
      cursor: not-allowed;
    }}

    /* Tarjetas generales */
    .card {{
      background: var(--bg-card);
      border: 1px solid var(--border-light);
      border-radius: var(--radius-lg);
      padding: 16px;
      box-shadow: var(--shadow-sm);
    }}

    /* Barra rápida de años (selección múltiple) */
    .year-bar-wrap {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      padding-bottom: 12px;
      border-bottom: 1px solid var(--border-light);
      margin-bottom: 12px;
    }}

    .year-bar-label {{
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-secondary);
      margin-right: 4px;
    }}

    .year-pill {{
      background: var(--bg-subtle);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      border-radius: 6px;
      padding: 4px 9px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.12s ease;
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }}

    .year-pill:hover {{
      background: var(--primary-light);
      border-color: #93c5fd;
      color: var(--primary);
    }}

    .year-pill.active {{
      background: var(--primary);
      border-color: var(--primary);
      color: #ffffff;
    }}

    .year-pill .cnt {{
      font-size: 10px;
      font-weight: 500;
      opacity: 0.8;
    }}

    /* Grilla de filtros */
    .filters-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 10px;
    }}

    .filters-title {{
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-secondary);
    }}

    .filters-hint {{
      font-size: 11px;
      color: var(--text-muted);
      font-weight: 500;
    }}

    .filters-summary {{
      font-size: 12px;
      font-weight: 700;
      color: var(--primary);
      background: var(--primary-light);
      border: 1px solid var(--primary-border);
      padding: 3px 10px;
      border-radius: 999px;
    }}

    .filters-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(235px, 1fr));
      gap: 10px;
    }}

    .filter-group {{
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
      position: relative;
    }}

    .filter-label {{
      font-size: 10.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.03em;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    .filter-select, .filter-input {{
      background-color: #ffffff;
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      padding: 6px 10px;
      font-size: 12px;
      color: var(--text-main);
      width: 100%;
      outline: none;
      transition: border-color 0.15s, box-shadow 0.15s;
    }}

    .filter-select:focus, .filter-input:focus {{
      border-color: #2563eb;
      box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.15);
    }}

    /* Desplegable Multi-Select y Rango de Fechas */
    .ms-wrap {{
      position: relative;
      width: 100%;
    }}

    .ms-btn {{
      background-color: #ffffff;
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      padding: 6px 10px;
      font-size: 12px;
      color: var(--text-main);
      width: 100%;
      text-align: left;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      transition: border-color 0.15s, background-color 0.15s, box-shadow 0.15s;
    }}

    .ms-btn:hover {{
      border-color: #94a3b8;
      background-color: #f8fafc;
    }}

    .ms-btn.active-select {{
      border-color: #1d4ed8;
      background-color: #eff6ff;
      color: #1e3a8a;
      font-weight: 700;
    }}

    .ms-btn-text {{
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      flex: 1;
    }}

    .ms-btn-badge {{
      background: #1d4ed8;
      color: #ffffff;
      font-size: 10px;
      font-weight: 800;
      padding: 1px 6px;
      border-radius: 999px;
      flex-shrink: 0;
    }}

    .ms-caret {{
      font-size: 10px;
      color: var(--text-muted);
      flex-shrink: 0;
    }}

    .ms-panel {{
      position: absolute;
      top: calc(100% + 4px);
      left: 0;
      min-width: 100%;
      width: 310px;
      max-width: 92vw;
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      box-shadow: var(--shadow-pop);
      z-index: 60;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}

    .ms-panel-wide {{
      width: 380px;
    }}

    .ms-top-bar {{
      padding: 8px;
      background: var(--bg-subtle);
      border-bottom: 1px solid var(--border-light);
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}

    .ms-search {{
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 8px;
      font-size: 11.5px;
      outline: none;
    }}

    .ms-search:focus {{
      border-color: #2563eb;
    }}

    .ms-actions {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 11px;
    }}

    .ms-action-link {{
      background: none;
      border: none;
      color: var(--primary);
      font-weight: 700;
      font-size: 11px;
      cursor: pointer;
      padding: 2px 4px;
      border-radius: 4px;
    }}

    .ms-action-link:hover {{
      background: var(--primary-light);
      text-decoration: underline;
    }}

    .ms-options {{
      max-height: 250px;
      overflow-y: auto;
      padding: 4px 0;
    }}

    .ms-opt {{
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 5px 10px;
      font-size: 11.5px;
      color: var(--text-main);
      cursor: pointer;
      user-select: none;
      transition: background 0.1s;
    }}

    .ms-opt:hover {{
      background: var(--primary-light);
    }}

    .ms-opt.checked {{
      background: #eff6ff;
      font-weight: 600;
      color: var(--primary);
    }}

    .ms-opt input[type="checkbox"] {{
      accent-color: var(--primary);
      width: 14px;
      height: 14px;
      cursor: pointer;
      flex-shrink: 0;
    }}

    .ms-opt-label {{
      flex: 1;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }}

    .ms-opt-cnt {{
      font-size: 10.5px;
      color: var(--text-muted);
      background: var(--bg-subtle);
      padding: 1px 5px;
      border-radius: 4px;
      border: 1px solid var(--border-light);
      flex-shrink: 0;
    }}

    /* Panel de rango de fechas (Inicio - Fin) */
    .date-range-body {{
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}

    .date-inputs-grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }}

    .date-field-box {{
      display: flex;
      flex-direction: column;
      gap: 3px;
    }}

    .date-field-box label {{
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--text-muted);
    }}

    .date-input {{
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 5px 7px;
      font-size: 11.5px;
      font-family: inherit;
      color: var(--text-main);
      width: 100%;
      outline: none;
    }}

    .date-input:focus {{
      border-color: #2563eb;
    }}

    .date-presets-title {{
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--text-muted);
      border-top: 1px solid var(--border-light);
      padding-top: 8px;
    }}

    .date-presets-list {{
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}

    .date-preset-btn {{
      background: var(--bg-subtle);
      border: 1px solid var(--border-light);
      border-radius: 5px;
      padding: 5px 8px;
      font-size: 11px;
      color: var(--text-secondary);
      text-align: left;
      cursor: pointer;
      display: flex;
      justify-content: space-between;
      align-items: center;
      transition: all 0.12s;
    }}

    .date-preset-btn:hover {{
      background: var(--primary-light);
      border-color: #93c5fd;
      color: var(--primary);
      font-weight: 600;
    }}

    .search-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-top: 10px;
      align-items: center;
    }}

    .search-box-wrap {{
      flex: 1;
      min-width: 260px;
    }}

    /* Chips de filtros activos */
    .active-chips-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      margin-top: 10px;
      padding-top: 10px;
      border-top: 1px dashed var(--border);
    }}

    .filter-chip {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: #1e3a8a;
      color: #ffffff;
      font-size: 11px;
      font-weight: 600;
      padding: 3px 9px;
      border-radius: 999px;
      max-width: 360px;
    }}

    .filter-chip span {{
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }}

    .filter-chip button {{
      background: transparent;
      border: none;
      color: #bfdbfe;
      font-weight: 800;
      font-size: 13px;
      cursor: pointer;
      line-height: 1;
    }}

    .filter-chip button:hover {{
      color: #ffffff;
    }}

    /* Tarjetas KPI */
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 12px;
    }}

    .kpi-card {{
      background: var(--bg-card);
      border: 1px solid var(--border-light);
      border-radius: var(--radius-lg);
      padding: 13px 15px;
      box-shadow: var(--shadow-sm);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-width: 0;
    }}

    .kpi-label {{
      font-size: 10.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-muted);
    }}

    .kpi-value {{
      font-size: 22px;
      font-weight: 800;
      color: var(--text-main);
      margin: 3px 0;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    .kpi-sub {{
      font-size: 11px;
      font-weight: 500;
      color: var(--text-secondary);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    /* Pestañas de navegación */
    .tabs-nav {{
      background: var(--bg-card);
      border: 1px solid var(--border-light);
      border-radius: var(--radius-lg);
      padding: 6px;
      box-shadow: var(--shadow-sm);
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}

    .tab-btn {{
      background: transparent;
      border: 1px solid transparent;
      border-radius: var(--radius-md);
      padding: 8px 14px;
      font-size: 12.5px;
      font-weight: 700;
      color: var(--text-secondary);
      cursor: pointer;
      transition: all 0.15s ease;
    }}

    .tab-btn:hover {{
      background: var(--bg-subtle);
      color: var(--text-main);
    }}

    .tab-btn.active {{
      background: var(--primary);
      color: #ffffff;
    }}

    /* Encabezados de sección */
    .section-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 12px;
    }}

    .section-title {{
      font-size: 15px;
      font-weight: 800;
      color: var(--text-main);
    }}

    .section-desc {{
      font-size: 12px;
      color: var(--text-muted);
      margin-top: 2px;
    }}

    .controls-inline {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      font-size: 12px;
    }}

    /* Tablas */
    .table-wrap {{
      overflow-x: auto;
      border: 1px solid var(--border-light);
      border-radius: var(--radius-md);
      background: #ffffff;
    }}

    .table-scroll-y {{
      max-height: 520px;
      overflow-y: auto;
    }}

    table {{
      width: 100%;
      border-collapse: collapse;
      text-align: left;
      font-size: 12px;
    }}

    thead {{
      background: var(--bg-subtle);
      border-bottom: 1px solid var(--border);
      position: sticky;
      top: 0;
      z-index: 5;
    }}

    th {{
      padding: 9px 11px;
      font-size: 10.5px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-secondary);
      white-space: nowrap;
    }}

    td {{
      padding: 10px 11px;
      border-bottom: 1px solid var(--border-light);
      vertical-align: top;
      color: var(--text-main);
    }}

    tbody tr:hover {{
      background-color: #f8fafc;
    }}

    .text-right {{
      text-align: right;
    }}

    .text-center {{
      text-align: center;
    }}

    .mono {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }}

    /* Enlaces y badges interactivos */
    .link-btn {{
      background: none;
      border: none;
      padding: 0;
      font: inherit;
      color: var(--primary);
      font-weight: 700;
      cursor: pointer;
      text-align: left;
    }}

    .link-btn:hover {{
      text-decoration: underline;
      color: var(--primary-hover);
    }}

    .badge {{
      display: inline-block;
      padding: 2px 7px;
      font-size: 10.5px;
      font-weight: 700;
      border-radius: var(--radius-sm);
      border: 1px solid transparent;
      line-height: 1.3;
    }}

    .badge-dip {{
      background: var(--dip-bg);
      color: var(--dip-text);
      border-color: var(--dip-border);
    }}

    .badge-sen {{
      background: var(--sen-bg);
      color: var(--sen-text);
      border-color: var(--sen-border);
    }}

    .badge-law {{
      background: var(--law-bg);
      color: var(--law-text);
      border-color: var(--law-border);
      cursor: pointer;
      text-align: left;
      transition: background 0.12s;
    }}

    .badge-law:hover {{
      background: #e0e7ff;
    }}

    .badge-term {{
      background: var(--term-bg);
      color: var(--term-text);
      border-color: var(--term-border);
      cursor: pointer;
      font-size: 10.5px;
      font-weight: 700;
      padding: 2px 6px;
      border-radius: 4px;
    }}

    .badge-term:hover {{
      background: #fef08a;
    }}

    .badge-ner {{
      background: #f1f5f9;
      color: #334155;
      border: 1px solid #cbd5e1;
      cursor: pointer;
      font-size: 10px;
      font-weight: 600;
      padding: 1.5px 6px;
      border-radius: 4px;
    }}

    .badge-ner:hover {{
      background: #e2e8f0;
      color: #0f172a;
    }}

    mark.hl-term {{
      background-color: #fef08a;
      color: #713f12;
      font-weight: 700;
      padding: 0 2px;
      border-radius: 3px;
    }}

    /* Barras de progreso */
    .progress-track {{
      width: 100%;
      background: #e2e8f0;
      height: 7px;
      border-radius: 999px;
      overflow: hidden;
    }}

    .progress-fill {{
      height: 100%;
      background: var(--primary);
      border-radius: 999px;
      transition: width 0.25s ease;
    }}

    /* Grillas de apartados */
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(420px, 1fr));
      gap: 14px;
    }}

    .grid-3 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 12px;
    }}

    .item-card {{
      border: 1px solid var(--border-light);
      border-radius: var(--radius-md);
      padding: 11px 13px;
      background: var(--bg-subtle);
      cursor: pointer;
      transition: all 0.15s ease;
    }}

    .item-card:hover {{
      background: var(--primary-light);
      border-color: #93c5fd;
    }}

    /* Paginación */
    .pagination-bar {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-top: 12px;
      font-size: 12px;
      color: var(--text-secondary);
    }}

    /* Filas de evolución anual */
    .year-row {{
      display: grid;
      grid-template-columns: 52px 1fr 170px;
      align-items: center;
      gap: 10px;
      padding: 6px 8px;
      border-radius: 6px;
      cursor: pointer;
      transition: background 0.12s;
    }}

    .year-row:hover {{
      background: var(--primary-light);
    }}

    .year-bar-stacked {{
      display: flex;
      height: 12px;
      background: #e2e8f0;
      border-radius: 999px;
      overflow: hidden;
    }}

    .year-bar-dip {{
      background: #1d4ed8;
      height: 100%;
    }}

    .year-bar-sen {{
      background: #059669;
      height: 100%;
    }}

    /* Modal de ficha documental */
    .modal-backdrop {{
      position: fixed;
      inset: 0;
      background: rgba(15, 23, 42, 0.55);
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
      z-index: 100;
    }}

    .modal-box {{
      background: #ffffff;
      border-radius: var(--radius-lg);
      max-width: 820px;
      width: 100%;
      max-height: 88vh;
      display: flex;
      flex-direction: column;
      box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.2);
      border: 1px solid var(--border);
      overflow: hidden;
    }}

    .modal-header {{
      padding: 14px 18px;
      background: var(--bg-subtle);
      border-bottom: 1px solid var(--border-light);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }}

    .modal-body {{
      padding: 18px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }}

    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 10px;
      background: var(--bg-subtle);
      padding: 12px;
      border-radius: var(--radius-md);
      border: 1px solid var(--border-light);
    }}

    .meta-item-label {{
      font-size: 10px;
      font-weight: 700;
      text-transform: uppercase;
      color: var(--text-muted);
    }}

    .meta-item-val {{
      font-size: 12.5px;
      font-weight: 700;
      color: var(--text-main);
      margin-top: 2px;
    }}

    .speech-full-box {{
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      padding: 14px 16px;
      font-size: 13.5px;
      line-height: 1.65;
      color: var(--text-main);
    }}

    footer {{
      text-align: center;
      font-size: 11px;
      color: var(--text-muted);
      padding: 10px 0 4px 0;
      border-top: 1px solid var(--border-light);
    }}

    @media (max-width: 768px) {{
      .grid-2 {{
        grid-template-columns: 1fr;
      }}
      .year-row {{
        grid-template-columns: 44px 1fr 110px;
      }}
    }}
  </style>
</head>
<body>
  <div class="container">

    <!-- CABECERA INSTITUCIONAL -->
    <header class="header-card">
      <div>
        <span class="header-tag">Congreso Nacional Argentino (1929–1939) · UNSAM · EPyG / ECyT</span>
        <h1 class="header-title">{titulo_dashboard}</h1>
        <p class="header-subtitle">{subtitulo_dashboard}</p>
      </div>
      <div class="header-actions">
        <button type="button" onclick="resetFilters()" class="btn btn-light">Restablecer filtros</button>
        <button type="button" onclick="exportFilteredCSV()" class="btn btn-primary">Exportar selección (CSV)</button>
      </div>
    </header>

    <!-- PANEL MULTIDIMENSIONAL DE FILTROS (SELECCIÓN MÚLTIPLE Y RANGO DE FECHAS) -->
    <section class="card">
      <!-- Barra rápida de filtro por Año (permite seleccionar uno o varios años a la vez) -->
      <div class="year-bar-wrap" id="quick-year-bar"></div>

      <div class="filters-header">
        <div>
          <span class="filters-title">Panel de Filtros de Selección Múltiple y Rango de Fechas</span>
          <span class="filters-hint"> · Podés marcar varias opciones a la vez en cada desplegable</span>
        </div>
        <span id="filter-count-summary" class="filters-summary"></span>
      </div>

      <div class="filters-grid">
        <!-- 1. Año de la sesión (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">1. Año de la Sesión</label>
          <div class="ms-wrap" id="ms-anio">
            <button type="button" class="ms-btn" id="btn-ms-anio" onclick="toggleDropdown('anio', event)">
              <span class="ms-btn-text" id="lbl-ms-anio">Todos los años</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel hidden" id="panel-anio" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('anio')">Seleccionar todos</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('anio')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-anio"></div>
            </div>
          </div>
        </div>

        <!-- 2. Provincia / Distrito (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">2. Provincia / Distrito</label>
          <div class="ms-wrap" id="ms-prov">
            <button type="button" class="ms-btn" id="btn-ms-prov" onclick="toggleDropdown('prov', event)">
              <span class="ms-btn-text" id="lbl-ms-prov">Todas las provincias</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel hidden" id="panel-prov" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-prov" placeholder="Buscar provincia..." oninput="filterDropdownSearch('prov', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('prov')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('prov')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-prov"></div>
            </div>
          </div>
        </div>

        <!-- 3. Partido Político (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">3. Partido Político</label>
          <div class="ms-wrap" id="ms-partido">
            <button type="button" class="ms-btn" id="btn-ms-partido" onclick="toggleDropdown('partido', event)">
              <span class="ms-btn-text" id="lbl-ms-partido">Todos los partidos</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel ms-panel-wide hidden" id="panel-partido" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-partido" placeholder="Buscar partido político..." oninput="filterDropdownSearch('partido', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('partido')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('partido')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-partido"></div>
            </div>
          </div>
        </div>

        <!-- 4. Ley que se está tratando (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">4. Ley Tratada en la Intervención</label>
          <div class="ms-wrap" id="ms-ley">
            <button type="button" class="ms-btn" id="btn-ms-ley" onclick="toggleDropdown('ley', event)">
              <span class="ms-btn-text" id="lbl-ms-ley">Todas las leyes tratadas</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel ms-panel-wide hidden" id="panel-ley" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-ley" placeholder="Buscar por número (ej. 11.747) o tema..." oninput="filterDropdownSearch('ley', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('ley')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('ley')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-ley"></div>
            </div>
          </div>
        </div>

        <!-- 5. Sesión en la que se trata (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">5. Sesión en la que se trata</label>
          <div class="ms-wrap" id="ms-sesion">
            <button type="button" class="ms-btn" id="btn-ms-sesion" onclick="toggleDropdown('sesion', event)">
              <span class="ms-btn-text" id="lbl-ms-sesion">Todas las sesiones</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel ms-panel-wide hidden" id="panel-sesion" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-sesion" placeholder="Buscar reunión, cámara o fecha..." oninput="filterDropdownSearch('sesion', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('sesion')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('sesion')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-sesion"></div>
            </div>
          </div>
        </div>

        <!-- 6. Fecha de la sesión (Desplegable Rango Inicio - Fin) -->
        <div class="filter-group">
          <label class="filter-label">6. Fecha de la Sesión (Inicio – Fin)</label>
          <div class="ms-wrap" id="ms-fecha">
            <button type="button" class="ms-btn" id="btn-ms-fecha" onclick="toggleDropdown('fecha', event)">
              <span class="ms-btn-text" id="lbl-ms-fecha">Todo el período (1929–1939)</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel ms-panel-wide hidden" id="panel-fecha" onclick="event.stopPropagation()">
              <div class="date-range-body">
                <div class="date-inputs-grid">
                  <div class="date-field-box">
                    <label for="f-fecha-desde">Fecha Inicio (Desde)</label>
                    <input type="date" id="f-fecha-desde" min="1929-01-01" max="1939-12-31" class="date-input" onchange="onDateRangeChange()" />
                  </div>
                  <div class="date-field-box">
                    <label for="f-fecha-hasta">Fecha Fin (Hasta)</label>
                    <input type="date" id="f-fecha-hasta" min="1929-01-01" max="1939-12-31" class="date-input" onchange="onDateRangeChange()" />
                  </div>
                </div>
                <div class="date-presets-title">Períodos y Debates Clave</div>
                <div class="date-presets-list">
                  <button type="button" class="date-preset-btn" onclick="setDateRange('1933-07-01', '1933-08-05')">
                    <span>Debate Pacto Roca-Runciman (Ley 11.693)</span>
                    <span class="mono">Jul–Ago 1933</span>
                  </button>
                  <button type="button" class="date-preset-btn" onclick="setDateRange('1933-08-01', '1933-09-30')">
                    <span>Debate Junta Nacional de Carnes (Ley 11.747)</span>
                    <span class="mono">Ago–Sep 1933</span>
                  </button>
                  <button type="button" class="date-preset-btn" onclick="setDateRange('1935-01-01', '1935-03-31')">
                    <span>Creación del Banco Central y Reforma Bancaria</span>
                    <span class="mono">Ene–Mar 1935</span>
                  </button>
                  <button type="button" class="date-preset-btn" onclick="setDateRange('1935-06-01', '1935-09-30')">
                    <span>Investigación del Comercio de Carnes en Senado</span>
                    <span class="mono">Jun–Sep 1935</span>
                  </button>
                </div>
                <div class="ms-actions" style="border-top: 1px solid var(--border-light); padding-top: 6px;">
                  <span id="date-range-status" style="font-size: 10.5px; color: var(--text-muted);">Sin límite de fechas activo</span>
                  <button type="button" class="ms-action-link" onclick="setDateRange('', '')">Limpiar rango</button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 7. Archivo de la sesión (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">7. Archivo de la Sesión (PDF)</label>
          <div class="ms-wrap" id="ms-archivo">
            <button type="button" class="ms-btn" id="btn-ms-archivo" onclick="toggleDropdown('archivo', event)">
              <span class="ms-btn-text" id="lbl-ms-archivo">Todos los archivos PDF</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel hidden" id="panel-archivo" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-archivo" placeholder="Buscar tomo PDF (ej. CD_1933)..." oninput="filterDropdownSearch('archivo', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('archivo')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('archivo')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-archivo"></div>
            </div>
          </div>
        </div>

        <!-- 8. Cámara Legislativa (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">8. Cámara Legislativa</label>
          <div class="ms-wrap" id="ms-camara">
            <button type="button" class="ms-btn" id="btn-ms-camara" onclick="toggleDropdown('camara', event)">
              <span class="ms-btn-text" id="lbl-ms-camara">Ambas cámaras</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel hidden" id="panel-camara" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('camara')">Seleccionar todas</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('camara')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-camara"></div>
            </div>
          </div>
        </div>

        <!-- 9. Concepto / Término buscado (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">9. Concepto / Término Buscado</label>
          <div class="ms-wrap" id="ms-termino">
            <button type="button" class="ms-btn" id="btn-ms-termino" onclick="toggleDropdown('termino', event)">
              <span class="ms-btn-text" id="lbl-ms-termino">Todos los términos</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel hidden" id="panel-termino" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-termino" placeholder="Buscar término..." oninput="filterDropdownSearch('termino', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('termino')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('termino')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-termino"></div>
            </div>
          </div>
        </div>

        <!-- 10. Entidad NER detectada (Multi-select) -->
        <div class="filter-group">
          <label class="filter-label">10. Entidad NER Detectada</label>
          <div class="ms-wrap" id="ms-entidad">
            <button type="button" class="ms-btn" id="btn-ms-entidad" onclick="toggleDropdown('entidad', event)">
              <span class="ms-btn-text" id="lbl-ms-entidad">Todas las entidades NER</span>
              <span class="ms-caret">▾</span>
            </button>
            <div class="ms-panel ms-panel-wide hidden" id="panel-entidad" onclick="event.stopPropagation()">
              <div class="ms-top-bar">
                <input type="text" class="ms-search" id="search-entidad" placeholder="Buscar institución, país o tratado..." oninput="filterDropdownSearch('entidad', this.value)" />
                <div class="ms-actions">
                  <button type="button" class="ms-action-link" onclick="selectAllInFilter('entidad')">Seleccionar visibles</button>
                  <button type="button" class="ms-action-link" onclick="clearFilterKey('entidad')">Limpiar</button>
                </div>
              </div>
              <div class="ms-options" id="opts-entidad"></div>
            </div>
          </div>
        </div>
      </div>

      <!-- Búsqueda por texto libre, parlamentario o número de ley -->
      <div class="search-row">
        <div class="search-box-wrap">
          <input
            type="text"
            id="f-busqueda-texto"
            oninput="applyFilters()"
            placeholder="Buscar por apellido de parlamentario, número o nombre de ley, o frase dentro del discurso..."
            class="filter-input"
          />
        </div>
      </div>

      <!-- Píldoras de filtros activos -->
      <div id="active-chips-container" class="active-chips-row hidden"></div>
    </section>

    <!-- INDICADORES RESUMEN (RECALCULADOS EN VIVO) -->
    <section class="kpi-grid">
      <div class="kpi-card">
        <span class="kpi-label">Intervenciones Filtradas</span>
        <div class="kpi-value" id="kpi-ints">0</div>
        <div class="kpi-sub" id="kpi-camaras">0 Diputados · 0 Senadores</div>
      </div>

      <div class="kpi-card">
        <span class="kpi-label">Volumen de Debate</span>
        <div class="kpi-value" id="kpi-pals">0</div>
        <div class="kpi-sub" id="kpi-pals-prom">0 palabras promedio por discurso</div>
      </div>

      <div class="kpi-card">
        <span class="kpi-label">Leyes Tratadas</span>
        <div class="kpi-value" id="kpi-leyes">0</div>
        <div class="kpi-sub" id="kpi-ley-top">—</div>
      </div>

      <div class="kpi-card">
        <span class="kpi-label">Sesiones y Archivos PDF</span>
        <div class="kpi-value" id="kpi-sesiones">0</div>
        <div class="kpi-sub" id="kpi-archivos">0 archivos de sesión</div>
      </div>

      <div class="kpi-card">
        <span class="kpi-label">Provincia más Activa (Per Cápita)</span>
        <div class="kpi-value" id="kpi-prov-lider" style="font-size: 17px;">—</div>
        <div class="kpi-sub" id="kpi-prov-ratio">—</div>
      </div>
    </section>

    <!-- NAVEGACIÓN DE LOS 5 APARTADOS -->
    <nav class="tabs-nav">
      <button type="button" onclick="switchTab('tab-tabla')" id="btn-tab-tabla" class="tab-btn active">
        1. Intervenciones Parlamentarias
      </button>
      <button type="button" onclick="switchTab('tab-leyes')" id="btn-tab-leyes" class="tab-btn">
        2. Leyes Tratadas en Recinto
      </button>
      <button type="button" onclick="switchTab('tab-sesiones')" id="btn-tab-sesiones" class="tab-btn">
        3. Sesiones, Fechas y Archivos (1929–1939)
      </button>
      <button type="button" onclick="switchTab('tab-provincias-partidos')" id="btn-tab-provincias-partidos" class="tab-btn">
        4. Provincias, Partidos y Oradores
      </button>
      <button type="button" onclick="switchTab('tab-ner')" id="btn-tab-ner" class="tab-btn">
        5. Conceptos y Entidades NER
      </button>
    </nav>

    <!-- APARTADO 1: TABLA DOCUMENTAL DE INTERVENCIONES -->
    <div id="tab-tabla" class="tab-content card">
      <div class="section-header">
        <div>
          <h2 class="section-title">Explorador Documental de Intervenciones Parlamentarias</h2>
          <p class="section-desc">
            Hacé clic en cualquier fecha, año, sesión, archivo PDF, provincia, partido o ley tratada para sumarlo al filtro, o en «Ver ficha» para inspeccionar el registro completo.
          </p>
        </div>
        <div class="controls-inline">
          <label for="sort-by" style="font-weight: 600; color: var(--text-secondary);">Ordenar por:</label>
          <select id="sort-by" onchange="renderFlatTable()" class="filter-select" style="width: auto;">
            <option value="fecha_asc">Fecha cronológica (1929 → 1939)</option>
            <option value="fecha_desc">Fecha reciente (1939 → 1929)</option>
            <option value="pals_desc">Mayor extensión (Palabras)</option>
            <option value="ley_asc">Ley tratada (A → Z)</option>
            <option value="prov_asc">Provincia (A → Z)</option>
            <option value="part_asc">Partido político (A → Z)</option>
            <option value="parl_asc">Parlamentario (A → Z)</option>
          </select>

          <select id="page-size" onchange="changePageSize()" class="filter-select" style="width: auto;">
            <option value="25">25 por página</option>
            <option value="50" selected>50 por página</option>
            <option value="100">100 por página</option>
            <option value="200">200 por página</option>
          </select>
        </div>
      </div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Fecha / Año</th>
              <th>Sesión en que se trata / Archivo PDF</th>
              <th>Provincia / Orador / Partido</th>
              <th style="min-width: 220px;">Ley que se está tratando</th>
              <th style="min-width: 360px;">Intervención y Entidades Detectadas</th>
            </tr>
          </thead>
          <tbody id="tbody-plana"></tbody>
        </table>
      </div>

      <div class="pagination-bar">
        <div id="pagination-info" style="font-weight: 600;"></div>
        <div class="controls-inline">
          <button type="button" onclick="prevPage()" id="btn-prev-page" class="btn btn-secondary">Anterior</button>
          <span id="page-indicator" class="mono" style="font-weight: 700; padding: 0 8px;"></span>
          <button type="button" onclick="nextPage()" id="btn-next-page" class="btn btn-secondary">Siguiente</button>
        </div>
      </div>
    </div>

    <!-- APARTADO 2: LEYES TRATADAS CUANDO ESTÁN LAS INTERVENCIONES -->
    <div id="tab-leyes" class="tab-content hidden card">
      <div class="section-header">
        <div>
          <h2 class="section-title">Leyes Tratadas y Debatidas durante las Intervenciones</h2>
          <p class="section-desc">
            Detalle de qué ley o proyecto de ley se está tratando cuando se producen las intervenciones. Hacé clic en una o varias leyes para filtrar sus discursos.
          </p>
        </div>
        <div style="min-width: 260px;">
          <input
            type="text"
            id="f-buscar-ley-tabla"
            oninput="renderLeyesTab()"
            placeholder="Filtrar ley por número o denominación..."
            class="filter-input"
          />
        </div>
      </div>

      <div class="table-wrap table-scroll-y">
        <table>
          <thead>
            <tr>
              <th>Ley Nacional Tratada (Número, Año y Denominación Oficial)</th>
              <th class="text-right">Intervenciones</th>
              <th class="text-right">Palabras</th>
              <th class="text-right">Sesiones</th>
              <th>Cámaras</th>
              <th>Años de Debate</th>
              <th style="width: 150px;">Peso en el Debate</th>
            </tr>
          </thead>
          <tbody id="tbody-leyes"></tbody>
        </table>
      </div>
    </div>

    <!-- APARTADO 3: SESIONES, FECHAS, ARCHIVOS Y EVOLUCIÓN ANUAL -->
    <div id="tab-sesiones" class="tab-content tab-stack hidden">
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Evolución Anual de las Intervenciones (1929–1939)</h2>
            <p class="section-desc">
              Distribución cronológica anual diferenciando Cámara de Diputados (azul) y Cámara de Senadores (verde). Hacé clic en uno o varios años para seleccionarlos.
            </p>
          </div>
          <span id="badge-anios-total" class="filters-summary"></span>
        </div>
        <div id="bars-evolucion-anual" style="display: flex; flex-direction: column; gap: 6px;"></div>
      </div>

      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Registro de Sesiones, Fechas Exactas y Archivos PDF de Origen</h2>
            <p class="section-desc">
              Cada fila corresponde a una sesión parlamentaria donde se registraron intervenciones del subconjunto activo.
            </p>
          </div>
        </div>
        <div class="table-wrap table-scroll-y">
          <table>
            <thead>
              <tr>
                <th>Fecha de la Sesión</th>
                <th>Año</th>
                <th>Sesión en la que se trata</th>
                <th>Cámara</th>
                <th>Archivo de la Sesión (PDF)</th>
                <th>Ley Principal Tratada en la Sesión</th>
                <th class="text-right">Intervenciones</th>
                <th class="text-right">Palabras</th>
              </tr>
            </thead>
            <tbody id="tbody-sesiones"></tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- APARTADO 4: PROVINCIAS, PARTIDOS POLÍTICOS Y ORADORES -->
    <div id="tab-provincias-partidos" class="tab-content tab-stack hidden">
      <!-- Provincias ponderadas -->
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Participación por Provincia (Volumen Bruto y Ponderación Per Cápita por Banca)</h2>
            <p class="section-desc">
              Actividad provincial ponderada según las 158 bancas constitucionales de Diputados (Censo de 1914) y las 30 bancas del Senado (2 por distrito). Hacé clic en una provincia para seleccionarla.
            </p>
          </div>
          <span class="filters-summary">158 Bancas Diputados · 30 Bancas Senado</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Provincia / Distrito</th>
                <th class="text-right">Total Intervenciones</th>
                <th class="text-right">Intervenciones Diputados</th>
                <th class="text-right">Bancas Dip.</th>
                <th class="text-right">Ints. / Banca (Dip.)</th>
                <th class="text-right">Palabras / Banca (Dip.)</th>
                <th class="text-right">Intervenciones Senado</th>
                <th style="width: 150px;">Intensidad Per Cápita</th>
              </tr>
            </thead>
            <tbody id="tbody-provincias"></tbody>
          </table>
        </div>
      </div>

      <!-- Partidos políticos -->
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Participación por Partido Político / Bloque</h2>
            <p class="section-desc">
              Hacé clic en cualquier partido político para filtrar las intervenciones de sus legisladores.
            </p>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Partido Político / Representación</th>
                <th class="text-right">Intervenciones</th>
                <th class="text-right">% sobre Selección</th>
                <th class="text-right">Palabras Pronunciadas</th>
                <th class="text-right">Oradores Activos</th>
                <th style="width: 170px;">Proporción</th>
              </tr>
            </thead>
            <tbody id="tbody-partidos"></tbody>
          </table>
        </div>
      </div>

      <!-- Oradores por cámara -->
      <div class="grid-2">
        <div class="card">
          <div class="section-header">
            <h3 class="section-title">Diputados con Mayor Participación</h3>
            <span class="badge badge-dip">Cámara de Diputados</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Parlamentario</th>
                  <th>Partido Político</th>
                  <th>Provincia</th>
                  <th class="text-right">Ints.</th>
                  <th class="text-right">Palabras</th>
                </tr>
              </thead>
              <tbody id="tbody-diputados"></tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="section-header">
            <h3 class="section-title">Senadores con Mayor Participación</h3>
            <span class="badge badge-sen">Cámara de Senadores</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Parlamentario</th>
                  <th>Partido Político</th>
                  <th>Provincia</th>
                  <th class="text-right">Ints.</th>
                  <th class="text-right">Palabras</th>
                </tr>
              </thead>
              <tbody id="tbody-senadores"></tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <!-- APARTADO 5: CONCEPTOS BUSCADOS Y ENTIDADES NER -->
    <div id="tab-ner" class="tab-content tab-stack hidden">
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Frecuencia de Conceptos y Términos Analizados</h2>
            <p class="section-desc">
              Cantidad de intervenciones y menciones totales de cada término dentro de la selección actual. Hacé clic en una o varias tarjetas para filtrar.
            </p>
          </div>
        </div>
        <div class="grid-3" id="grid-palabras-buscadas"></div>
      </div>

      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Entidades Nombradas (NER) Co-ocurrentes en las Intervenciones</h2>
            <p class="section-desc">
              Instituciones económicas oficiales y corporativas, países socios y tratados detectados en los discursos filtrados. Hacé clic en cualquier entidad para seleccionarla.
            </p>
          </div>
        </div>
        <div class="grid-3" id="grid-categorias-ner"></div>
      </div>
    </div>

    <!-- MODAL DE FICHA DOCUMENTAL COMPLETA -->
    <div id="modal-detalle" class="modal-backdrop hidden" onclick="closeModalOnBackdrop(event)">
      <div class="modal-box">
        <div class="modal-header">
          <div>
            <div style="font-size: 11px; font-weight: 700; color: var(--primary); text-transform: uppercase;" id="m-sub">Ficha Documental de Intervención</div>
            <div style="font-size: 16px; font-weight: 800; color: var(--text-main);" id="m-title">—</div>
          </div>
          <button type="button" onclick="closeSpeechModal()" class="btn btn-secondary">Cerrar ventana</button>
        </div>
        <div class="modal-body">
          <div class="meta-grid" id="m-meta-grid"></div>
          <div>
            <div class="meta-item-label" style="margin-bottom: 5px;">Ley(es) Tratada(s) durante la Intervención</div>
            <div id="m-leyes-box" style="display: flex; flex-wrap: wrap; gap: 6px;"></div>
          </div>
          <div>
            <div class="meta-item-label" style="margin-bottom: 5px;">Conceptos y Entidades NER Detectadas</div>
            <div id="m-ner-box" style="display: flex; flex-wrap: wrap; gap: 6px;"></div>
          </div>
          <div>
            <div class="meta-item-label" style="margin-bottom: 5px;">Extracto Documental de la Intervención</div>
            <div class="speech-full-box" id="m-texto"></div>
          </div>
        </div>
      </div>
    </div>

    <footer>
      Proyecto de Investigación en Ciencia de Datos e Historia Económica · Congreso Nacional Argentino (1929–1939) · Documento HTML Autocontenido.
    </footer>
  </div>

  <script>
    const DASHBOARD_DATA = {payload_js};
    const ALL_ROWS = DASHBOARD_DATA.intervenciones || [];
    const BANCAS_DIP = DASHBOARD_DATA.bancas_diputados || {{}};
    const ROW_BY_ID = {{}};
    for (const r of ALL_ROWS) ROW_BY_ID[r.id] = r;

    // Estado de filtros de selección múltiple (Set por cada dimensión) y rango de fechas (Inicio - Fin)
    const SELECTED = {{
      anio: new Set(),
      prov: new Set(),
      partido: new Set(),
      ley: new Set(),
      sesion: new Set(),
      archivo: new Set(),
      camara: new Set(),
      termino: new Set(),
      entidad: new Set(),
    }};

    const DROPDOWN_META = {{
      anio: {{ allLabel: 'Todos los años', sortAsc: true }},
      prov: {{ allLabel: 'Todas las provincias', sortAsc: false }},
      partido: {{ allLabel: 'Todos los partidos', sortAsc: false }},
      ley: {{ allLabel: 'Todas las leyes tratadas', sortAsc: false }},
      sesion: {{ allLabel: 'Todas las sesiones', sortAsc: false }},
      archivo: {{ allLabel: 'Todos los archivos PDF', sortAsc: true }},
      camara: {{ allLabel: 'Ambas cámaras', sortAsc: false }},
      termino: {{ allLabel: 'Todos los términos', sortAsc: false }},
      entidad: {{ allLabel: 'Todas las entidades NER', sortAsc: false }},
    }};

    const DROPDOWN_SEARCH = {{}};
    let LAST_COUNTS_MAP = {{}};
    let dateFrom = '';
    let dateTo = '';
    let openDropdownKey = null;

    let filteredRows = [...ALL_ROWS];
    let currentPage = 1;
    let pageSize = 50;

    function normalizeTextJS(str) {{
      if (!str) return '';
      return String(str)
        .toLowerCase()
        .normalize('NFD')
        .replace(/[\\u0300-\\u036f]/g, '')
        .replace(/(?<=\\d)\\.(?=\\d{{3}}\\b)/g, '')
        .replace(/\\b([a-z])\\s*\\.\\s*([a-z])(?:\\s*\\.\\s*([a-z]))?(?:\\s*\\.\\s*([a-z]))?\\.?/g, '$1$2$3$4')
        .replace(/\\bley\\s+(?:n[°ºo\\.]*|nro\\.?|num\\.?|numero)\\s*(?=\\d)/g, 'ley ')
        .replace(/[^a-z0-9\\s]+/g, ' ')
        .replace(/\\s+/g, ' ')
        .trim();
    }}

    function escapeHtml(str) {{
      return String(str || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }}

    function buildHighlightRegex(terms) {{
      const patterns = [];
      for (const rawTerm of terms) {{
        const norm = normalizeTextJS(rawTerm);
        if (!norm) continue;
        const tokens = norm.split(' ').filter(Boolean);
        if (!tokens.length) continue;
        const tokRegexes = tokens.map(tk => {{
          let out = '';
          for (const ch of tk) {{
            if (ch === 'a') out += '[aáàä]';
            else if (ch === 'e') out += '[eéèë]';
            else if (ch === 'i') out += '[iíìï]';
            else if (ch === 'o') out += '[oóòö]';
            else if (ch === 'u') out += '[uúùü]';
            else if (ch === 'n') out += '[nñ]';
            else if (/\\d/.test(ch)) out += ch + '\\\\.?';
            else out += ch.replace(/[.*+?^${{}}()|[\\]\\\\]/g, '\\\\$&');
          }}
          if (tk.length >= 4 && /^[a-z]+$/.test(tk) && !tk.endsWith('s')) {{
            out += '(?:s|es)?';
          }}
          return out;
        }});
        patterns.push(tokRegexes.join('[\\\\s\\\\.\\\\-\\\\–\\\\—\\\\/°º]+'));
      }}
      if (!patterns.length) return null;
      try {{
        return new RegExp('(' + patterns.join('|') + ')', 'gi');
      }} catch (e) {{
        return null;
      }}
    }}

    function highlightText(text, terms) {{
      const safe = escapeHtml(text);
      const rx = buildHighlightRegex(terms);
      if (!rx) return safe;
      return safe.replace(rx, '<mark class="hl-term">$1</mark>');
    }}

    // Control de apertura/cierre de desplegables
    function toggleDropdown(key, evt) {{
      if (evt) evt.stopPropagation();
      const targetPanel = document.getElementById('panel-' + key);
      if (!targetPanel) return;
      const isCurrentlyOpen = !targetPanel.classList.contains('hidden');
      closeAllDropdowns();
      if (!isCurrentlyOpen) {{
        targetPanel.classList.remove('hidden');
        openDropdownKey = key;
        const searchInput = document.getElementById('search-' + key);
        if (searchInput) searchInput.focus();
      }}
    }}

    function closeAllDropdowns() {{
      document.querySelectorAll('.ms-panel').forEach(p => p.classList.add('hidden'));
      openDropdownKey = null;
    }}

    document.addEventListener('click', () => closeAllDropdowns());
    document.addEventListener('keydown', e => {{
      if (e.key === 'Escape') {{
        closeAllDropdowns();
        closeSpeechModal();
      }}
    }});

    // Manejo de selección múltiple
    function toggleFilterOption(key, val) {{
      const s = SELECTED[key];
      if (!s) return;
      const strVal = String(val);
      if (s.has(strVal)) s.delete(strVal);
      else s.add(strVal);
      applyFilters();
    }}

    function selectAllInFilter(key) {{
      const s = SELECTED[key];
      if (!s) return;
      const countsMap = LAST_COUNTS_MAP[key] || {{}};
      const q = normalizeTextJS(DROPDOWN_SEARCH[key] || '');
      for (const val of Object.keys(countsMap)) {{
        if (!q || normalizeTextJS(val).includes(q)) {{
          s.add(String(val));
        }}
      }}
      applyFilters();
    }}

    function clearFilterKey(key) {{
      const s = SELECTED[key];
      if (!s) return;
      s.clear();
      const searchEl = document.getElementById('search-' + key);
      if (searchEl) searchEl.value = '';
      DROPDOWN_SEARCH[key] = '';
      applyFilters();
    }}

    function filterDropdownSearch(key, queryStr) {{
      DROPDOWN_SEARCH[key] = queryStr || '';
      renderMultiSelectOptions(key, LAST_COUNTS_MAP[key] || {{}});
    }}

    function updateMultiSelectButtonLabel(key, totalAvailable) {{
      const btn = document.getElementById('btn-ms-' + key);
      const lbl = document.getElementById('lbl-ms-' + key);
      if (!btn || !lbl) return;
      const s = SELECTED[key];
      const meta = DROPDOWN_META[key];
      if (!s || s.size === 0) {{
        lbl.textContent = `${{meta.allLabel}} (${{totalAvailable}})`;
        btn.classList.remove('active-select');
      }} else if (s.size === 1) {{
        const onlyVal = Array.from(s)[0];
        lbl.textContent = onlyVal;
        btn.classList.add('active-select');
      }} else {{
        const arr = Array.from(s);
        lbl.textContent = `${{s.size}} seleccionados (${{arr.slice(0, 2).join(', ')}}…)`;
        btn.classList.add('active-select');
      }}
    }}

    function renderMultiSelectOptions(key, countsMap) {{
      const container = document.getElementById('opts-' + key);
      if (!container) return;
      const meta = DROPDOWN_META[key];
      const s = SELECTED[key];
      const q = normalizeTextJS(DROPDOWN_SEARCH[key] || '');

      const allKeys = new Set([...Object.keys(countsMap), ...Array.from(s)]);
      let entries = Array.from(allKeys).map(k => [k, countsMap[k] || 0]);

      if (meta.sortAsc) {{
        entries.sort((a, b) => String(a[0]).localeCompare(String(b[0])));
      }} else {{
        entries.sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
      }}

      updateMultiSelectButtonLabel(key, Object.keys(countsMap).length);

      if (q) {{
        entries = entries.filter(([val]) => normalizeTextJS(val).includes(q));
      }}

      if (entries.length === 0) {{
        container.innerHTML = `<div style="padding: 10px; font-size: 11px; color: var(--text-muted); text-align: center;">Sin opciones coincidentes</div>`;
        return;
      }}

      container.innerHTML = '';
      for (const [val, cnt] of entries) {{
        const strVal = String(val);
        const isChecked = s.has(strVal);
        const row = document.createElement('label');
        row.className = 'ms-opt' + (isChecked ? ' checked' : '');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = isChecked;
        cb.onchange = () => toggleFilterOption(key, strVal);

        const spanText = document.createElement('span');
        spanText.className = 'ms-opt-label';
        spanText.title = strVal;
        spanText.textContent = strVal;

        const spanCnt = document.createElement('span');
        spanCnt.className = 'ms-opt-cnt mono';
        spanCnt.textContent = cnt.toLocaleString('es-AR');

        row.appendChild(cb);
        row.appendChild(spanText);
        row.appendChild(spanCnt);
        container.appendChild(row);
      }}
    }}

    // Manejo de Rango de Fechas (Inicio - Fin)
    function onDateRangeChange() {{
      const d1 = document.getElementById('f-fecha-desde')?.value || '';
      const d2 = document.getElementById('f-fecha-hasta')?.value || '';
      dateFrom = d1;
      dateTo = d2;
      updateDateRangeButtonUI();
      applyFilters();
    }}

    function setDateRange(fromStr, toStr) {{
      dateFrom = fromStr || '';
      dateTo = toStr || '';
      const el1 = document.getElementById('f-fecha-desde');
      const el2 = document.getElementById('f-fecha-hasta');
      if (el1) el1.value = dateFrom;
      if (el2) el2.value = dateTo;
      updateDateRangeButtonUI();
      applyFilters();
    }}

    function updateDateRangeButtonUI() {{
      const btn = document.getElementById('btn-ms-fecha');
      const lbl = document.getElementById('lbl-ms-fecha');
      const st = document.getElementById('date-range-status');
      if (!btn || !lbl) return;

      if (dateFrom && dateTo) {{
        lbl.textContent = `${{dateFrom}} → ${{dateTo}}`;
        btn.classList.add('active-select');
        if (st) st.textContent = `Filtrando desde ${{dateFrom}} hasta ${{dateTo}}`;
      }} else if (dateFrom) {{
        lbl.textContent = `Desde ${{dateFrom}}`;
        btn.classList.add('active-select');
        if (st) st.textContent = `Filtrando desde ${{dateFrom}} en adelante`;
      }} else if (dateTo) {{
        lbl.textContent = `Hasta ${{dateTo}}`;
        btn.classList.add('active-select');
        if (st) st.textContent = `Filtrando hasta ${{dateTo}}`;
      }} else {{
        lbl.textContent = 'Todo el período (1929–1939)';
        btn.classList.remove('active-select');
        if (st) st.textContent = 'Sin límite de fechas activo';
      }}
    }}

    function renderQuickYearBar(countsByYear) {{
      const bar = document.getElementById('quick-year-bar');
      if (!bar) return;
      const isAll = SELECTED.anio.size === 0;
      let html = `<span class="year-bar-label">Filtro Rápido por Año (Multi-selección):</span>`;
      html += `<button type="button" onclick="clearFilterKey('anio')" class="year-pill ${{isAll ? 'active' : ''}}">Todos (1929–1939)</button>`;
      for (let y = 1929; y <= 1939; y++) {{
        const cnt = countsByYear[y] || 0;
        const active = SELECTED.anio.has(String(y));
        html += `<button type="button" onclick="toggleFilterOption('anio', '${{y}}')" class="year-pill ${{active ? 'active' : ''}}">${{y}} <span class="cnt">(${{cnt}})</span></button>`;
      }}
      bar.innerHTML = html;
    }}

    function rowMatchesSingleFilter(r, key) {{
      const s = SELECTED[key];
      if (!s || s.size === 0) return true;
      if (key === 'anio') return s.has(String(r.anio));
      if (key === 'prov') return s.has(r.prov);
      if (key === 'partido') return s.has(r.partido);
      if (key === 'sesion') return s.has(r.sesion);
      if (key === 'archivo') return s.has(r.archivo);
      if (key === 'camara') return s.has(r.camara);
      if (key === 'ley') {{
        const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
        return leyesArr.some(l => s.has(l));
      }}
      if (key === 'termino') {{
        return Array.isArray(r.terminos) && r.terminos.some(t => s.has(t));
      }}
      if (key === 'entidad') {{
        return Array.isArray(r.ner) && r.ner.some(n => s.has(n.e));
      }}
      return true;
    }}

    function rowMatchesDateRange(r) {{
      if (dateFrom && r.fecha < dateFrom) return false;
      if (dateTo && r.fecha > dateTo) return false;
      return true;
    }}

    function updateCascadingDropdowns() {{
      const rawQuery = document.getElementById('f-busqueda-texto')?.value || '';
      const normQuery = normalizeTextJS(rawQuery);
      const keys = Object.keys(SELECTED);

      function matchesExcept(r, ignoreKey) {{
        if (!rowMatchesDateRange(r)) return false;
        for (const k of keys) {{
          if (k === ignoreKey) continue;
          if (!rowMatchesSingleFilter(r, k)) return false;
        }}
        if (normQuery) {{
          const haystack = normalizeTextJS(
            r.parl + ' ' + r.partido + ' ' + r.prov + ' ' + r.ley + ' ' + r.sesion + ' ' + r.archivo + ' ' + r.texto
          );
          if (!haystack.includes(normQuery)) return false;
        }}
        return true;
      }}

      const counts = {{
        anio: {{}}, prov: {{}}, partido: {{}}, ley: {{}},
        sesion: {{}}, archivo: {{}}, camara: {{}}, termino: {{}}, entidad: {{}}
      }};

      for (const r of ALL_ROWS) {{
        if (matchesExcept(r, 'anio')) counts.anio[r.anio] = (counts.anio[r.anio] || 0) + 1;
        if (matchesExcept(r, 'prov')) counts.prov[r.prov] = (counts.prov[r.prov] || 0) + 1;
        if (matchesExcept(r, 'partido')) counts.partido[r.partido] = (counts.partido[r.partido] || 0) + 1;
        if (matchesExcept(r, 'sesion')) counts.sesion[r.sesion] = (counts.sesion[r.sesion] || 0) + 1;
        if (matchesExcept(r, 'archivo')) counts.archivo[r.archivo] = (counts.archivo[r.archivo] || 0) + 1;
        if (matchesExcept(r, 'camara')) counts.camara[r.camara] = (counts.camara[r.camara] || 0) + 1;

        if (matchesExcept(r, 'ley')) {{
          const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
          for (const l of leyesArr) counts.ley[l] = (counts.ley[l] || 0) + 1;
        }}
        if (matchesExcept(r, 'termino') && Array.isArray(r.terminos)) {{
          for (const t of r.terminos) counts.termino[t] = (counts.termino[t] || 0) + 1;
        }}
        if (matchesExcept(r, 'entidad') && Array.isArray(r.ner)) {{
          for (const n of r.ner) counts.entidad[n.e] = (counts.entidad[n.e] || 0) + 1;
        }}
      }}

      LAST_COUNTS_MAP = counts;
      renderQuickYearBar(counts.anio);

      for (const k of keys) {{
        renderMultiSelectOptions(k, counts[k]);
      }}
    }}

    function renderActiveChips() {{
      const container = document.getElementById('active-chips-container');
      const labels = {{
        anio: 'Año',
        prov: 'Provincia',
        partido: 'Partido',
        ley: 'Ley',
        sesion: 'Sesión',
        archivo: 'Archivo PDF',
        camara: 'Cámara',
        termino: 'Término',
        entidad: 'Entidad NER',
      }};
      const chips = [];

      if (dateFrom || dateTo) {{
        const txt = (dateFrom && dateTo)
          ? `Fecha: ${{dateFrom}} a ${{dateTo}}`
          : (dateFrom ? `Fecha: desde ${{dateFrom}}` : `Fecha: hasta ${{dateTo}}`);
        chips.push(`
          <span class="filter-chip" title="${{escapeHtml(txt)}}">
            <span>${{escapeHtml(txt)}}</span>
            <button type="button" onclick="setDateRange('', '')" title="Quitar rango de fechas">×</button>
          </span>
        `);
      }}

      for (const [key, label] of Object.entries(labels)) {{
        for (const val of SELECTED[key]) {{
          chips.push(`
            <span class="filter-chip" title="${{escapeHtml(label + ': ' + val)}}">
              <span>${{escapeHtml(label)}}: ${{escapeHtml(val)}}</span>
              <button type="button" onclick="toggleFilterOption('${{key}}', '${{escapeHtml(val)}}')" title="Quitar opción">×</button>
            </span>
          `);
        }}
      }}

      const q = (document.getElementById('f-busqueda-texto')?.value || '').trim();
      if (q) {{
        chips.push(`
          <span class="filter-chip">
            <span>Texto: "${{escapeHtml(q)}}"</span>
            <button type="button" onclick="clearTextSearch()" title="Quitar búsqueda">×</button>
          </span>
        `);
      }}

      if (chips.length > 0) {{
        container.innerHTML = `<span style="font-size: 11px; font-weight: 700; color: var(--text-muted);">Filtros activos (${{chips.length}}):</span>` + chips.join('');
        container.classList.remove('hidden');
      }} else {{
        container.innerHTML = '';
        container.classList.add('hidden');
      }}
    }}

    function clearTextSearch() {{
      const el = document.getElementById('f-busqueda-texto');
      if (el) el.value = '';
      applyFilters();
    }}

    function applyFilters() {{
      const rawQuery = document.getElementById('f-busqueda-texto')?.value || '';
      const normQuery = normalizeTextJS(rawQuery);
      const keys = Object.keys(SELECTED);

      filteredRows = ALL_ROWS.filter(r => {{
        if (!rowMatchesDateRange(r)) return false;
        for (const k of keys) {{
          if (!rowMatchesSingleFilter(r, k)) return false;
        }}
        if (normQuery) {{
          const haystack = normalizeTextJS(
            r.parl + ' ' + r.partido + ' ' + r.prov + ' ' + r.ley + ' ' + r.sesion + ' ' + r.archivo + ' ' + r.texto
          );
          if (!haystack.includes(normQuery)) return false;
        }}
        return true;
      }});

      document.getElementById('filter-count-summary').textContent =
        `Mostrando ${{filteredRows.length.toLocaleString('es-AR')}} de ${{ALL_ROWS.length.toLocaleString('es-AR')}} intervenciones`;

      updateCascadingDropdowns();
      renderActiveChips();
      currentPage = 1;
      renderAllViews();
    }}

    function resetFilters() {{
      for (const k of Object.keys(SELECTED)) {{
        SELECTED[k].clear();
        DROPDOWN_SEARCH[k] = '';
        const sEl = document.getElementById('search-' + k);
        if (sEl) sEl.value = '';
      }}
      dateFrom = '';
      dateTo = '';
      const d1 = document.getElementById('f-fecha-desde');
      const d2 = document.getElementById('f-fecha-hasta');
      if (d1) d1.value = '';
      if (d2) d2.value = '';
      updateDateRangeButtonUI();

      const q = document.getElementById('f-busqueda-texto');
      if (q) q.value = '';
      const ql = document.getElementById('f-buscar-ley-tabla');
      if (ql) ql.value = '';

      applyFilters();
    }}

    function quickFilter(key, value) {{
      if (key === 'fecha') {{
        setDateRange(String(value), String(value));
        return;
      }}
      const s = SELECTED[key];
      if (!s) return;
      const strVal = String(value);
      if (s.has(strVal)) s.delete(strVal);
      else s.add(strVal);
      applyFilters();
    }}

    function switchTab(tabId) {{
      document.querySelectorAll('.tab-content').forEach(el => el.classList.add('hidden'));
      const target = document.getElementById(tabId);
      if (target) target.classList.remove('hidden');
      document.querySelectorAll('.tab-btn').forEach(btn => btn.classList.remove('active'));
      const activeBtn = document.getElementById('btn-' + tabId);
      if (activeBtn) activeBtn.classList.add('active');
    }}

    function renderAllViews() {{
      renderKPIs();
      renderFlatTable();
      renderLeyesTab();
      renderSesionesAniosTab();
      renderProvinciasYPartidosTab();
      renderPalabrasYNER();
    }}

    // 1. Indicadores KPI
    function renderKPIs() {{
      const totalInts = filteredRows.length;
      let dip = 0, sen = 0, totalPals = 0;
      const sesSet = new Set(), arcSet = new Set(), leyCounts = {{}}, provDipCounts = {{}};

      for (const r of filteredRows) {{
        if (r.camara === 'Diputados') {{
          dip++;
          if (r.prov && BANCAS_DIP[r.prov]) {{
            provDipCounts[r.prov] = (provDipCounts[r.prov] || 0) + 1;
          }}
        }} else if (r.camara === 'Senadores') {{
          sen++;
        }}
        totalPals += (r.pals || 0);
        sesSet.add(r.sesion);
        arcSet.add(r.archivo);
        const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
        for (const l of leyesArr) {{
          if (l && !l.startsWith('Debate general')) leyCounts[l] = (leyCounts[l] || 0) + 1;
        }}
      }}

      document.getElementById('kpi-ints').textContent = totalInts.toLocaleString('es-AR');
      document.getElementById('kpi-camaras').textContent = `${{dip.toLocaleString('es-AR')}} Diputados · ${{sen.toLocaleString('es-AR')}} Senadores`;
      document.getElementById('kpi-pals').textContent = totalPals.toLocaleString('es-AR');
      const prom = totalInts > 0 ? Math.round(totalPals / totalInts) : 0;
      document.getElementById('kpi-pals-prom').textContent = `${{prom.toLocaleString('es-AR')}} palabras promedio / discurso`;

      const leyEntries = Object.entries(leyCounts).sort((a, b) => b[1] - a[1]);
      document.getElementById('kpi-leyes').textContent = leyEntries.length.toLocaleString('es-AR');
      document.getElementById('kpi-ley-top').textContent = leyEntries.length > 0
        ? `${{leyEntries[0][0]}} (${{leyEntries[0][1]}})`
        : 'Debate general / Sin ley específica';

      document.getElementById('kpi-sesiones').textContent = sesSet.size.toLocaleString('es-AR');
      document.getElementById('kpi-archivos').textContent = `${{arcSet.size.toLocaleString('es-AR')}} archivos PDF de sesión`;

      let bestProv = '—', bestRatio = 0;
      for (const [pr, cnt] of Object.entries(provDipCounts)) {{
        const bancas = BANCAS_DIP[pr] || 1;
        const ratio = cnt / bancas;
        if (ratio > bestRatio) {{
          bestRatio = ratio;
          bestProv = pr;
        }}
      }}
      document.getElementById('kpi-prov-lider').textContent = bestProv;
      document.getElementById('kpi-prov-ratio').textContent = bestRatio > 0
        ? `${{bestRatio.toFixed(2)}} intervenciones / banca en Diputados`
        : 'Sin intervenciones en Diputados';
    }}

    // 2. Apartado 1: Tabla Documental de Intervenciones
    function renderFlatTable() {{
      const sortBy = document.getElementById('sort-by').value || 'fecha_asc';
      const sorted = [...filteredRows];

      if (sortBy === 'fecha_asc') sorted.sort((a, b) => a.fecha.localeCompare(b.fecha) || a.pag - b.pag || a.id - b.id);
      else if (sortBy === 'fecha_desc') sorted.sort((a, b) => b.fecha.localeCompare(a.fecha) || a.pag - b.pag || a.id - b.id);
      else if (sortBy === 'pals_desc') sorted.sort((a, b) => b.pals - a.pals);
      else if (sortBy === 'ley_asc') sorted.sort((a, b) => a.ley.localeCompare(b.ley) || a.fecha.localeCompare(b.fecha));
      else if (sortBy === 'prov_asc') sorted.sort((a, b) => a.prov.localeCompare(b.prov) || a.fecha.localeCompare(b.fecha));
      else if (sortBy === 'part_asc') sorted.sort((a, b) => a.partido.localeCompare(b.partido) || a.fecha.localeCompare(b.fecha));
      else if (sortBy === 'parl_asc') sorted.sort((a, b) => a.parl.localeCompare(b.parl) || a.fecha.localeCompare(b.fecha));

      const total = sorted.length;
      const totalPages = Math.max(1, Math.ceil(total / pageSize));
      if (currentPage > totalPages) currentPage = totalPages;

      const startIdx = (currentPage - 1) * pageSize;
      const pageItems = sorted.slice(startIdx, startIdx + pageSize);

      const tbody = document.getElementById('tbody-plana');
      tbody.innerHTML = '';

      const selectedTerms = Array.from(SELECTED.termino);
      const rawQuery = document.getElementById('f-busqueda-texto').value || '';

      if (pageItems.length === 0) {{
        tbody.innerHTML = `
          <tr>
            <td colspan="5" class="text-center" style="padding: 32px; color: var(--text-muted); font-weight: 600;">
              No se encontraron intervenciones para la combinación de filtros seleccionada.
            </td>
          </tr>`;
      }} else {{
        for (const r of pageItems) {{
          const tr = document.createElement('tr');

          const termsToHighlight = selectedTerms.length > 0 ? [...selectedTerms] : [...(r.terminos || [])];
          if (rawQuery.trim()) termsToHighlight.push(rawQuery.trim());

          const pillsTerminos = (r.terminos || []).map(t => {{
            const cnt = (r.menciones && r.menciones[t]) ? r.menciones[t] : 1;
            return `<button type="button" onclick="quickFilter('termino', '${{escapeHtml(t)}}')" class="badge-term">${{escapeHtml(t)}} (${{cnt}})</button>`;
          }}).join(' ');

          const pillsNer = (r.ner || []).slice(0, 4).map(n => {{
            return `<button type="button" onclick="quickFilter('entidad', '${{escapeHtml(n.e)}}')" class="badge-ner" title="${{escapeHtml(n.c)}}">${{escapeHtml(n.e)}}</button>`;
          }}).join(' ');

          const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
          const leyesBadges = leyesArr.map(l => {{
            return `<button type="button" onclick="quickFilter('ley', '${{escapeHtml(l)}}')" class="badge badge-law" style="display: block; margin-bottom: 4px; width: 100%;">${{escapeHtml(l)}}</button>`;
          }}).join('');

          const camBadgeClass = r.camara === 'Diputados' ? 'badge-dip' : 'badge-sen';

          tr.innerHTML = `
            <td style="white-space: nowrap;">
              <button type="button" onclick="quickFilter('fecha', '${{escapeHtml(r.fecha)}}')" class="link-btn mono">${{escapeHtml(r.fecha)}}</button>
              <div style="margin-top: 3px;">
                <button type="button" onclick="quickFilter('anio', '${{r.anio}}')" class="link-btn" style="font-size: 11px; color: var(--text-muted); font-weight: 600;">Año ${{r.anio}}</button>
              </div>
              <div style="margin-top: 4px;">
                <span class="badge ${{camBadgeClass}}">${{escapeHtml(r.camara)}}</span>
              </div>
            </td>
            <td style="white-space: nowrap;">
              <button type="button" onclick="quickFilter('sesion', '${{escapeHtml(r.sesion)}}')" class="link-btn" style="display: block; color: var(--text-main);">
                ${{escapeHtml(r.sesion_corta || r.sesion)}}
              </button>
              <button type="button" onclick="quickFilter('archivo', '${{escapeHtml(r.archivo)}}')" class="link-btn mono" style="display: block; font-size: 11px; margin-top: 3px;">
                Archivo: ${{escapeHtml(r.archivo)}}
              </button>
              <div class="mono" style="font-size: 11px; color: var(--text-muted); margin-top: 2px;">
                Página ${{r.pag}} · ID #${{r.id}}
              </div>
            </td>
            <td>
              <div style="font-weight: 700; color: var(--text-main);">${{escapeHtml(r.parl)}}</div>
              <button type="button" onclick="quickFilter('partido', '${{escapeHtml(r.partido)}}')" class="link-btn" style="font-size: 11.5px; display: block; margin-top: 2px;">
                ${{escapeHtml(r.partido)}}
              </button>
              <button type="button" onclick="quickFilter('prov', '${{escapeHtml(r.prov)}}')" class="link-btn" style="font-size: 11px; color: var(--text-secondary); display: block; margin-top: 2px;">
                Provincia: ${{escapeHtml(r.prov)}}
              </button>
            </td>
            <td style="max-width: 290px;">
              ${{leyesBadges}}
            </td>
            <td>
              <div style="display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-bottom: 6px;">
                ${{pillsTerminos}}
                ${{pillsNer}}
                <span class="mono" style="font-size: 10.5px; color: var(--text-muted); margin-left: auto;">
                  ${{r.pals.toLocaleString('es-AR')}} palabras
                </span>
                <button type="button" onclick="openSpeechModal(${{r.id}})" class="btn btn-secondary" style="padding: 2px 8px; font-size: 10.5px;">
                  Ver ficha
                </button>
              </div>
              <p style="font-size: 12px; color: var(--text-secondary); line-height: 1.55;">
                ${{highlightText(r.texto, termsToHighlight)}}
              </p>
            </td>
          `;
          tbody.appendChild(tr);
        }}
      }}

      document.getElementById('pagination-info').textContent =
        total > 0
          ? `Mostrando registros ${{(startIdx + 1).toLocaleString('es-AR')}} a ${{Math.min(startIdx + pageSize, total).toLocaleString('es-AR')}} de ${{total.toLocaleString('es-AR')}} intervenciones`
          : '0 intervenciones';
      document.getElementById('page-indicator').textContent = `Página ${{currentPage}} de ${{totalPages}}`;
      document.getElementById('btn-prev-page').disabled = currentPage <= 1;
      document.getElementById('btn-next-page').disabled = currentPage >= totalPages;
    }}

    function prevPage() {{
      if (currentPage > 1) {{
        currentPage--;
        renderFlatTable();
      }}
    }}

    function nextPage() {{
      const totalPages = Math.max(1, Math.ceil(filteredRows.length / pageSize));
      if (currentPage < totalPages) {{
        currentPage++;
        renderFlatTable();
      }}
    }}

    function changePageSize() {{
      pageSize = parseInt(document.getElementById('page-size').value || '50', 10);
      currentPage = 1;
      renderFlatTable();
    }}

    // Modal de Ficha Documental
    function openSpeechModal(id) {{
      const r = ROW_BY_ID[id];
      if (!r) return;
      document.getElementById('m-sub').textContent = `${{r.camara}} · ${{r.sesion_corta || r.sesion}} · ID #${{r.id}}`;
      document.getElementById('m-title').textContent = `${{r.parl}} (${{r.partido}})`;

      const metaGrid = document.getElementById('m-meta-grid');
      metaGrid.innerHTML = `
        <div>
          <div class="meta-item-label">Fecha de la Sesión</div>
          <div class="meta-item-val mono">${{escapeHtml(r.fecha)}} (Año ${{r.anio}})</div>
        </div>
        <div>
          <div class="meta-item-label">Sesión en la que se trata</div>
          <div class="meta-item-val">${{escapeHtml(r.sesion_corta || r.sesion)}}</div>
        </div>
        <div>
          <div class="meta-item-label">Archivo de la Sesión (PDF)</div>
          <div class="meta-item-val mono">${{escapeHtml(r.archivo)}} (Pág. ${{r.pag}})</div>
        </div>
        <div>
          <div class="meta-item-label">Provincia / Distrito</div>
          <div class="meta-item-val">${{escapeHtml(r.prov)}}</div>
        </div>
        <div>
          <div class="meta-item-label">Partido Político</div>
          <div class="meta-item-val">${{escapeHtml(r.partido)}}</div>
        </div>
        <div>
          <div class="meta-item-label">Extensión del Discurso</div>
          <div class="meta-item-val mono">${{r.pals.toLocaleString('es-AR')}} palabras</div>
        </div>
      `;

      const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
      document.getElementById('m-leyes-box').innerHTML = leyesArr.map(l =>
        `<button type="button" onclick="closeSpeechModal(); quickFilter('ley', '${{escapeHtml(l)}}');" class="badge badge-law" style="padding: 4px 10px; font-size: 11.5px;">${{escapeHtml(l)}}</button>`
      ).join('');

      const termsTags = (r.terminos || []).map(t =>
        `<button type="button" onclick="closeSpeechModal(); quickFilter('termino', '${{escapeHtml(t)}}');" class="badge-term">${{escapeHtml(t)}}</button>`
      ).join('');
      const nerTags = (r.ner || []).map(n =>
        `<button type="button" onclick="closeSpeechModal(); quickFilter('entidad', '${{escapeHtml(n.e)}}');" class="badge-ner">${{escapeHtml(n.e)}} (${{escapeHtml(n.c)}})</button>`
      ).join('');
      document.getElementById('m-ner-box').innerHTML = termsTags + nerTags;

      document.getElementById('m-texto').innerHTML = highlightText(r.texto, r.terminos || []);
      document.getElementById('modal-detalle').classList.remove('hidden');
    }}

    function closeSpeechModal() {{
      document.getElementById('modal-detalle').classList.add('hidden');
    }}

    function closeModalOnBackdrop(e) {{
      if (e.target && e.target.id === 'modal-detalle') closeSpeechModal();
    }}

    // 3. Apartado 2: Leyes Tratadas
    function renderLeyesTab() {{
      const leyMap = {{}};
      for (const r of filteredRows) {{
        const leyesArr = Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley];
        for (const l of leyesArr) {{
          if (!leyMap[l]) {{
            leyMap[l] = {{ ley: l, ints: 0, pals: 0, sesiones: new Set(), camaras: new Set(), anios: new Set() }};
          }}
          leyMap[l].ints++;
          leyMap[l].pals += (r.pals || 0);
          leyMap[l].sesiones.add(r.sesion);
          leyMap[l].camaras.add(r.camara);
          leyMap[l].anios.add(r.anio);
        }}
      }}

      const qLey = normalizeTextJS(document.getElementById('f-buscar-ley-tabla')?.value || '');
      let leyList = Object.values(leyMap);
      if (qLey) {{
        leyList = leyList.filter(item => normalizeTextJS(item.ley).includes(qLey));
      }}
      leyList.sort((a, b) => b.ints - a.ints || b.pals - a.pals);

      const maxInts = leyList.length > 0 ? Math.max(1, leyList[0].ints) : 1;
      const tbody = document.getElementById('tbody-leyes');
      tbody.innerHTML = '';

      if (leyList.length === 0) {{
        tbody.innerHTML = `<tr><td colspan="7" class="text-center" style="padding: 24px; color: var(--text-muted);">No se encontraron leyes para ese criterio.</td></tr>`;
        return;
      }}

      for (const item of leyList) {{
        const barW = Math.round((item.ints / maxInts) * 100);
        const aniosSorted = Array.from(item.anios).sort().join(', ');
        const camsSorted = Array.from(item.camaras).sort().join(' · ');
        const tr = document.createElement('tr');
        tr.style.cursor = 'pointer';
        tr.onclick = () => {{
          quickFilter('ley', item.ley);
          switchTab('tab-tabla');
        }};
        tr.innerHTML = `
          <td style="font-weight: 700; color: var(--law-text);">${{escapeHtml(item.ley)}}</td>
          <td class="text-right mono" style="font-weight: 800;">${{item.ints.toLocaleString('es-AR')}}</td>
          <td class="text-right mono" style="color: var(--text-secondary);">${{item.pals.toLocaleString('es-AR')}}</td>
          <td class="text-right mono">${{item.sesiones.size.toLocaleString('es-AR')}}</td>
          <td style="font-size: 11px; color: var(--text-secondary);">${{escapeHtml(camsSorted)}}</td>
          <td class="mono" style="font-size: 11px; color: var(--text-muted);">${{escapeHtml(aniosSorted)}}</td>
          <td>
            <div class="progress-track">
              <div class="progress-fill" style="width: ${{barW}}%; background: var(--law-text);"></div>
            </div>
          </td>
        `;
        tbody.appendChild(tr);
      }}
    }}

    // 4. Apartado 3: Sesiones, Fechas, Archivos y Evolución Anual
    function renderSesionesAniosTab() {{
      const anioStats = {{}};
      for (let y = 1929; y <= 1939; y++) {{
        anioStats[y] = {{ total: 0, dip: 0, sen: 0, pals: 0 }};
      }}
      const sesMap = {{}};

      for (const r of filteredRows) {{
        if (!anioStats[r.anio]) anioStats[r.anio] = {{ total: 0, dip: 0, sen: 0, pals: 0 }};
        anioStats[r.anio].total++;
        anioStats[r.anio].pals += (r.pals || 0);
        if (r.camara === 'Diputados') anioStats[r.anio].dip++;
        else anioStats[r.anio].sen++;

        const sKey = r.sesion;
        if (!sesMap[sKey]) {{
          sesMap[sKey] = {{
            fecha: r.fecha,
            anio: r.anio,
            sesion: r.sesion,
            sesion_corta: r.sesion_corta || r.sesion,
            camara: r.camara,
            archivo: r.archivo,
            ints: 0,
            pals: 0,
            leyCounts: {{}}
          }};
        }}
        sesMap[sKey].ints++;
        sesMap[sKey].pals += (r.pals || 0);
        sesMap[sKey].leyCounts[r.ley] = (sesMap[sKey].leyCounts[r.ley] || 0) + 1;
      }}

      document.getElementById('badge-anios-total').textContent = `${{filteredRows.length.toLocaleString('es-AR')}} intervenciones en total`;
      const barsContainer = document.getElementById('bars-evolucion-anual');
      barsContainer.innerHTML = '';
      const maxAnio = Math.max(1, ...Object.values(anioStats).map(x => x.total));

      for (let y = 1929; y <= 1939; y++) {{
        const st = anioStats[y];
        const wDip = Math.round((st.dip / maxAnio) * 100);
        const wSen = Math.round((st.sen / maxAnio) * 100);
        const row = document.createElement('div');
        row.className = 'year-row';
        row.onclick = () => quickFilter('anio', String(y));
        row.innerHTML = `
          <span class="mono" style="font-weight: 800; color: var(--text-main);">${{y}}</span>
          <div class="year-bar-stacked">
            <div class="year-bar-dip" style="width: ${{wDip}}%;" title="Diputados: ${{st.dip}}"></div>
            <div class="year-bar-sen" style="width: ${{wSen}}%;" title="Senadores: ${{st.sen}}"></div>
          </div>
          <span class="mono text-right" style="font-size: 11.5px; color: var(--text-secondary);">
            <strong>${{st.total.toLocaleString('es-AR')}}</strong> (${{st.dip}} D · ${{st.sen}} S)
          </span>
        `;
        barsContainer.appendChild(row);
      }}

      const tbodySes = document.getElementById('tbody-sesiones');
      tbodySes.innerHTML = '';
      const sesList = Object.values(sesMap).sort((a, b) => b.ints - a.ints || a.fecha.localeCompare(b.fecha));

      for (const s of sesList) {{
        const topLeyEntry = Object.entries(s.leyCounts).sort((a, b) => b[1] - a[1])[0];
        const topLey = topLeyEntry ? topLeyEntry[0] : 'Debate general / Sin ley específica';
        const camBadgeClass = s.camara === 'Diputados' ? 'badge-dip' : 'badge-sen';

        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td class="mono" style="white-space: nowrap;">
            <button type="button" onclick="quickFilter('fecha', '${{escapeHtml(s.fecha)}}'); switchTab('tab-tabla');" class="link-btn">${{escapeHtml(s.fecha)}}</button>
          </td>
          <td class="mono">
            <button type="button" onclick="quickFilter('anio', '${{s.anio}}'); switchTab('tab-tabla');" class="link-btn">${{s.anio}}</button>
          </td>
          <td>
            <button type="button" onclick="quickFilter('sesion', '${{escapeHtml(s.sesion)}}'); switchTab('tab-tabla');" class="link-btn" style="color: var(--text-main);">
              ${{escapeHtml(s.sesion_corta)}}
            </button>
          </td>
          <td><span class="badge ${{camBadgeClass}}">${{escapeHtml(s.camara)}}</span></td>
          <td class="mono">
            <button type="button" onclick="quickFilter('archivo', '${{escapeHtml(s.archivo)}}'); switchTab('tab-tabla');" class="link-btn">
              ${{escapeHtml(s.archivo)}}
            </button>
          </td>
          <td>
            <button type="button" onclick="quickFilter('ley', '${{escapeHtml(topLey)}}'); switchTab('tab-tabla');" class="badge badge-law">
              ${{escapeHtml(topLey)}}
            </button>
          </td>
          <td class="text-right mono" style="font-weight: 800;">${{s.ints.toLocaleString('es-AR')}}</td>
          <td class="text-right mono" style="color: var(--text-secondary);">${{s.pals.toLocaleString('es-AR')}}</td>
        `;
        tbodySes.appendChild(tr);
      }}
    }}

    // 5. Apartado 4: Provincias, Partidos y Oradores
    function renderProvinciasYPartidosTab() {{
      const provMap = {{}};
      const partMap = {{}};
      const dipMap = {{}}, senMap = {{}};

      for (const r of filteredRows) {{
        // Provincias
        if (r.prov && BANCAS_DIP[r.prov]) {{
          if (!provMap[r.prov]) {{
            provMap[r.prov] = {{ prov: r.prov, totalInts: 0, dipInts: 0, dipPals: 0, senInts: 0 }};
          }}
          provMap[r.prov].totalInts++;
          if (r.camara === 'Diputados') {{
            provMap[r.prov].dipInts++;
            provMap[r.prov].dipPals += (r.pals || 0);
          }} else if (r.camara === 'Senadores') {{
            provMap[r.prov].senInts++;
          }}
        }}

        // Partidos
        const pKey = r.partido || 'Sin Especificar';
        if (!partMap[pKey]) partMap[pKey] = {{ ints: 0, pals: 0, oradores: new Set() }};
        partMap[pKey].ints++;
        partMap[pKey].pals += (r.pals || 0);
        partMap[pKey].oradores.add(r.parl);

        // Oradores individuales
        if (r.parl && !r.parl.startsWith('Presidencia') && !r.parl.startsWith('Poder Ejecutivo')) {{
          const target = r.camara === 'Diputados' ? dipMap : senMap;
          if (!target[r.parl]) {{
            target[r.parl] = {{ parl: r.parl, partido: r.partido, prov: r.prov, ints: 0, pals: 0 }};
          }}
          target[r.parl].ints++;
          target[r.parl].pals += (r.pals || 0);
        }}
      }}

      // Render Provincias
      const provList = Object.values(provMap).map(item => {{
        const bancas = BANCAS_DIP[item.prov] || 1;
        return {{
          ...item,
          bancas,
          ratioInts: item.dipInts / bancas,
          ratioPals: Math.round(item.dipPals / bancas),
        }};
      }});
      provList.sort((a, b) => b.ratioInts - a.ratioInts || b.totalInts - a.totalInts);
      const maxRatio = provList.length > 0 ? Math.max(provList[0].ratioInts, 0.01) : 1;

      const tbodyProv = document.getElementById('tbody-provincias');
      tbodyProv.innerHTML = '';
      for (const p of provList) {{
        const barW = Math.round((p.ratioInts / maxRatio) * 100);
        const tr = document.createElement('tr');
        tr.style.cursor = 'pointer';
        tr.onclick = () => {{
          quickFilter('prov', p.prov);
          switchTab('tab-tabla');
        }};
        tr.innerHTML = `
          <td style="font-weight: 700;">${{escapeHtml(p.prov)}}</td>
          <td class="text-right mono">${{p.totalInts.toLocaleString('es-AR')}}</td>
          <td class="text-right mono" style="font-weight: 600;">${{p.dipInts.toLocaleString('es-AR')}}</td>
          <td class="text-right mono" style="color: var(--text-muted);">${{p.bancas}}</td>
          <td class="text-right mono" style="font-weight: 800; color: var(--primary);">${{p.ratioInts.toFixed(2)}}</td>
          <td class="text-right mono" style="color: var(--text-secondary);">${{p.ratioPals.toLocaleString('es-AR')}}</td>
          <td class="text-right mono" style="color: var(--sen-text);">${{p.senInts.toLocaleString('es-AR')}}</td>
          <td>
            <div class="progress-track">
              <div class="progress-fill" style="width: ${{barW}}%; background: var(--accent-purple);"></div>
            </div>
          </td>
        `;
        tbodyProv.appendChild(tr);
      }}

      // Render Partidos
      const tbodyPart = document.getElementById('tbody-partidos');
      tbodyPart.innerHTML = '';
      const partList = Object.entries(partMap).sort((a, b) => b[1].ints - a[1].ints);
      const totalInts = Math.max(1, filteredRows.length);
      const maxPartInts = partList.length > 0 ? Math.max(1, partList[0][1].ints) : 1;

      for (const [pName, st] of partList) {{
        const pct = ((st.ints / totalInts) * 100).toFixed(1);
        const barW = Math.round((st.ints / maxPartInts) * 100);
        const tr = document.createElement('tr');
        tr.style.cursor = 'pointer';
        tr.onclick = () => {{
          quickFilter('partido', pName);
          switchTab('tab-tabla');
        }};
        tr.innerHTML = `
          <td style="font-weight: 700;">${{escapeHtml(pName)}}</td>
          <td class="text-right mono" style="font-weight: 800; color: var(--primary);">${{st.ints.toLocaleString('es-AR')}}</td>
          <td class="text-right mono">${{pct}}%</td>
          <td class="text-right mono" style="color: var(--text-secondary);">${{st.pals.toLocaleString('es-AR')}}</td>
          <td class="text-right mono">${{st.oradores.size}}</td>
          <td>
            <div class="progress-track">
              <div class="progress-fill" style="width: ${{barW}}%;"></div>
            </div>
          </td>
        `;
        tbodyPart.appendChild(tr);
      }}

      // Render Oradores
      const fillOradores = (tbodyId, mapObj) => {{
        const tbody = document.getElementById(tbodyId);
        tbody.innerHTML = '';
        const list = Object.values(mapObj).sort((a, b) => b.ints - a.ints || b.pals - a.pals).slice(0, 15);
        if (!list.length) {{
          tbody.innerHTML = '<tr><td colspan="5" class="text-center" style="padding: 16px; color: var(--text-muted);">Sin registros en esta selección</td></tr>';
          return;
        }}
        for (const item of list) {{
          const tr = document.createElement('tr');
          tr.style.cursor = 'pointer';
          tr.onclick = () => {{
            document.getElementById('f-busqueda-texto').value = item.parl;
            applyFilters();
            switchTab('tab-tabla');
          }};
          tr.innerHTML = `
            <td style="font-weight: 700;">${{escapeHtml(item.parl)}}</td>
            <td style="font-size: 11px; color: var(--text-secondary);">${{escapeHtml(item.partido)}}</td>
            <td style="font-size: 11px; color: var(--text-secondary);">${{escapeHtml(item.prov)}}</td>
            <td class="text-right mono" style="font-weight: 800;">${{item.ints.toLocaleString('es-AR')}}</td>
            <td class="text-right mono" style="color: var(--text-muted);">${{item.pals.toLocaleString('es-AR')}}</td>
          `;
          tbody.appendChild(tr);
        }}
      }};

      fillOradores('tbody-diputados', dipMap);
      fillOradores('tbody-senadores', senMap);
    }}

    // 6. Apartado 5: Conceptos Buscados y Entidades NER
    function renderPalabrasYNER() {{
      const termInts = {{}}, termMenc = {{}};
      const nerByCategory = {{}};

      for (const r of filteredRows) {{
        if (Array.isArray(r.terminos)) {{
          for (const t of r.terminos) {{
            termInts[t] = (termInts[t] || 0) + 1;
            termMenc[t] = (termMenc[t] || 0) + ((r.menciones && r.menciones[t]) ? r.menciones[t] : 1);
          }}
        }}
        if (Array.isArray(r.ner)) {{
          for (const item of r.ner) {{
            const cat = item.c || 'Otras Entidades';
            if (!nerByCategory[cat]) nerByCategory[cat] = {{}};
            nerByCategory[cat][item.e] = (nerByCategory[cat][item.e] || 0) + (item.f || 1);
          }}
        }}
      }}

      const gridWords = document.getElementById('grid-palabras-buscadas');
      gridWords.innerHTML = '';
      const maxWordInts = Math.max(1, ...Object.values(termInts));

      DASHBOARD_DATA.terminos_buscados.forEach(tObj => {{
        const etq = tObj.etiqueta;
        const ints = termInts[etq] || 0;
        const menc = termMenc[etq] || 0;
        const pct = Math.round((ints / maxWordInts) * 100);

        const card = document.createElement('div');
        card.className = 'item-card';
        card.onclick = () => {{
          quickFilter('termino', etq);
          switchTab('tab-tabla');
        }};
        card.innerHTML = `
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <span style="font-weight: 800; color: var(--text-main);">${{escapeHtml(etq)}}</span>
            <span class="badge badge-dip mono">${{ints.toLocaleString('es-AR')}} discursos</span>
          </div>
          <div style="display: flex; justify-content: space-between; font-size: 11px; color: var(--text-muted); margin: 5px 0 7px 0;">
            <span>Búsqueda: <code>${{escapeHtml(tObj.normalizado)}}</code></span>
            <span class="mono">${{menc.toLocaleString('es-AR')}} menciones</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" style="width: ${{pct}}%;"></div>
          </div>
        `;
        gridWords.appendChild(card);
      }});

      const gridNER = document.getElementById('grid-categorias-ner');
      gridNER.innerHTML = '';
      const catEntries = Object.entries(nerByCategory);
      if (catEntries.length === 0) {{
        gridNER.innerHTML = '<div style="color: var(--text-muted); padding: 16px;">Sin entidades NER registradas para esta selección.</div>';
      }} else {{
        for (const [catName, entMap] of catEntries) {{
          const sortedEnts = Object.entries(entMap).sort((a, b) => b[1] - a[1]).slice(0, 12);
          const maxEnt = sortedEnts.length > 0 ? sortedEnts[0][1] : 1;
          const rowsHtml = sortedEnts.map(([eName, cnt]) => {{
            const w = Math.round((cnt / maxEnt) * 100);
            return `
              <div onclick="quickFilter('entidad', '${{escapeHtml(eName)}}'); switchTab('tab-tabla');" style="cursor: pointer; padding: 4px 0;">
                <div style="display: flex; justify-content: space-between; font-size: 11.5px; margin-bottom: 3px;">
                  <span style="font-weight: 600; color: var(--text-secondary);">${{escapeHtml(eName)}}</span>
                  <span class="mono" style="font-weight: 800; color: var(--text-main);">${{cnt.toLocaleString('es-AR')}}</span>
                </div>
                <div class="progress-track" style="height: 5px;">
                  <div class="progress-fill" style="width: ${{w}}%; background: var(--law-text);"></div>
                </div>
              </div>
            `;
          }}).join('');

          const box = document.createElement('div');
          box.className = 'card';
          box.style.padding = '13px';
          box.innerHTML = `
            <div style="display: flex; justify-content: space-between; border-bottom: 1px solid var(--border-light); padding-bottom: 6px; margin-bottom: 8px;">
              <span style="font-size: 11.5px; font-weight: 800; text-transform: uppercase; color: var(--text-main);">${{escapeHtml(catName)}}</span>
              <span class="mono" style="font-size: 10.5px; color: var(--text-muted);">Menciones</span>
            </div>
            <div>${{rowsHtml}}</div>
          `;
          gridNER.appendChild(box);
        }}
      }}
    }}

    // Exportación a CSV (UTF-8 con BOM para compatibilidad directa con Excel)
    function exportFilteredCSV() {{
      const headers = [
        'id_intervencion', 'fecha_sesion', 'anio', 'camara', 'sesion',
        'archivo_sesion', 'numero_pagina', 'provincia', 'parlamentario',
        'partido_politico', 'ley_tratada', 'leyes_asociadas', 'palabras_detectadas', 'num_palabras', 'intervencion'
      ];
      const csvRows = [headers.join(',')];
      for (const r of filteredRows) {{
        const vals = [
          r.id,
          `"${{String(r.fecha).replace(/"/g, '""')}}"`,
          r.anio,
          `"${{String(r.camara).replace(/"/g, '""')}}"`,
          `"${{String(r.sesion).replace(/"/g, '""')}}"`,
          `"${{String(r.archivo).replace(/"/g, '""')}}"`,
          r.pag,
          `"${{String(r.prov).replace(/"/g, '""')}}"`,
          `"${{String(r.parl).replace(/"/g, '""')}}"`,
          `"${{String(r.partido).replace(/"/g, '""')}}"`,
          `"${{String(r.ley).replace(/"/g, '""')}}"`,
          `"${{String((r.leyes || []).join(' | ')).replace(/"/g, '""')}}"`,
          `"${{String((r.terminos || []).join('; ')).replace(/"/g, '""')}}"`,
          r.pals,
          `"${{String(r.texto).replace(/"/g, '""')}}"`
        ];
        csvRows.push(vals.join(','));
      }}
      const blob = new Blob(['\\uFEFF' + csvRows.join('\\n')], {{ type: 'text/csv;charset=utf-8;' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'intervenciones_filtradas_ner_1929_1939.csv';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }}

    document.addEventListener('DOMContentLoaded', () => {{
      updateDateRangeButtonUI();
      applyFilters();
    }});
  </script>
</body>
</html>
'''


def generar_dashboard_desde_palabras(
    lista_palabras: List[str],
    titulo_dashboard: str = "Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y NER",
    subtitulo_dashboard: Optional[str] = None,
    ruta_salida: Optional[str] = None,
    forzar_recarga_supabase: bool = False,
    max_caracteres_extracto: int = 900,
) -> str:
    """
    Genera el Dashboard HTML interactivo y autocontenido a partir de `lista_palabras`.
    Si el caché local existe y `forzar_recarga_supabase=False`, opera sin requerir red.
    """
    supabase_client = None
    if forzar_recarga_supabase:
        from database_connection import supabase as supabase_client

    if ruta_salida is None:
        ruta_salida = os.path.join(DIR_GRAFICOS, "dashboard_roca_runciman_ner.html")

    df = cargar_datos_intervenciones(supabase_client, forzar_recarga=forzar_recarga_supabase)
    datos_dashboard = procesar_intervenciones_por_palabras(
        df=df,
        lista_palabras=lista_palabras,
        max_caracteres_extracto=max_caracteres_extracto,
    )
    html_content = construir_html_dashboard_estandarizado(
        datos_dashboard=datos_dashboard,
        titulo_dashboard=titulo_dashboard,
        subtitulo_dashboard=subtitulo_dashboard,
    )

    os.makedirs(os.path.dirname(os.path.abspath(ruta_salida)), exist_ok=True)
    with open(ruta_salida, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(
        f"[OK] Dashboard autocontenido generado exitosamente en: '{ruta_salida}' "
        f"({len(datos_dashboard['intervenciones']):,d} intervenciones · {len(html_content):,d} bytes)"
    )
    return ruta_salida


# Alias para retrocompatibilidad e importación directa
generar_dashboard_ner = generar_dashboard_desde_palabras


def main():
    parser = argparse.ArgumentParser(
        description="Generador reproducible de Dashboard Analítico NER autocontenido (1929-1939)"
    )
    parser.add_argument(
        "--palabras",
        nargs="+",
        default=None,
        help="Lista de palabras o frases a buscar (ej. --palabras 'Roca-Runciman' 'Ley 11.693' 'Frigorífico')",
    )
    parser.add_argument(
        "--titulo",
        type=str,
        default="Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y NER",
        help="Título del dashboard HTML.",
    )
    parser.add_argument(
        "--salida",
        type=str,
        default=os.path.join(DIR_GRAFICOS, "dashboard_roca_runciman_ner.html"),
        help="Ruta del archivo HTML de salida.",
    )
    parser.add_argument(
        "--recalcular",
        action="store_true",
        help="Fuerza la recarga de las tablas 3NF desde Supabase ignorando el caché local.",
    )
    args = parser.parse_args()

    palabras_a_usar = args.palabras if args.palabras else PALABRAS_DEFAULT_COMERCIO_EXTERIOR
    generar_dashboard_desde_palabras(
        lista_palabras=palabras_a_usar,
        titulo_dashboard=args.titulo,
        ruta_salida=args.salida,
        forzar_recarga_supabase=args.recalcular,
    )


if __name__ == "__main__":
    main()
