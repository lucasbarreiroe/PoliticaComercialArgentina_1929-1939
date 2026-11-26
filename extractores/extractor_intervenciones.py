#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Extractor de intervenciones parlamentarias desde los Diarios de Sesiones (1929–1939).

Versión corregida para el esquema 3NF de Supabase y lectura geométrica de 4 columnas:
1. Cada hoja digitalizada en formato pliego doble (`DOBLE_PLIEGO`) contiene 2 carillas
   y cada carilla tiene 2 columnas de debate (4 columnas totales por página del PDF).
   Usa PyMuPDF para separar primero carilla izquierda/derecha y luego calcular el eje
   vertical óptimo entre columnas dentro de cada carilla.
2. Tratar como ancho completo (`FULL`) las cabeceras de apertura de sesión (fecha,
   número de reunión, presidencia, listas de presentes/ausentes y SUMARIO) sin
   mezclarlas con las columnas de debate, descartando las nóminas de asistencia.
3. Cortar y descartar cornisas repetitivas, notas al pie, tablas presupuestarias,
   lecturas literales de proyectos/despachos (`PROYECTO DE LEY`, `Vuestra Comisión`),
   cierres de sesión y anexos (`LEYES SANCIONADAS`, `NOMENCLÁTOR`, `INSERCIÓN SOLICITADA`,
   `ASUNTOS ENTRADOS`, `RAMÓN COLUMBA`).
4. Mapear oradores y sesiones contra el esquema relacional 3NF (`personas`,
   `mandatos_legislativos`, `tomos_diarios_sesiones`, `sesiones`, `intervenciones`).
"""

import argparse
import difflib
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
DIR_DB = ROOT_DIR / "base_de_datos"
if str(DIR_DB) not in sys.path:
    sys.path.insert(0, str(DIR_DB))

from extractores.extractor_sumarios_leyes import (
    _agrupar_palabras_en_lineas_visuales,
    _calcular_divisor_columnas_optimo,
    REGEX_APERTURA_REUNION,
    REGEX_PAGINA_INDICE,
    REGEX_PALABRA_SUMARIO,
    REGEX_TITULO_SUMARIO_LINEA,
)

REGEX_CABEZAL_INTERV = re.compile(
    r"^(?:\d{1,4}\s+|[\-\_\.\s]+\d{1,4}\s+)?(?:"
    r"Reuni[oó]n\s+n[uúâ°º]m[\.\,\s]*\d*"
    r"|CONGRESO\s+NACIONAL(?:\s+\d{1,4})?"
    r"|C\s*[AÁ]\s*M\s*A\s*R\s*A\s+D\s*E\s+(?:D\s*I\s*P\s*U\s*T\s*A\s*D\s*O\s*S|S\s*E\s*N\s*A\s*D\s*O\s*R\s*E\s*S)"
    r"|(?:ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|SETIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE)\s+\d{1,2}\s+DE\s+19[23]\d"
    r"|\d+\s*[\.ªº°a\*]?\s*Reuni[oó]n\.\s*Cont\."
    r"|DIARIO\s+DE\s+SESIONES"
    r"|Sesi[oó]n\s+de\s+Asamble[ar]"
    r")",
    re.IGNORECASE,
)

REGEX_INICIO_APERTURA = re.compile(
    r"(?:^\s*(?:\d{1,3}|[IVXLCDM]{1,4})\s*[ªº°a\.\>\|]*\s*R\s*E\s*U\s*N\s*I\s*[OÓ]\s*N"
    r"|^\s*P\s*R\s*E\s*S\s*I\s*D\s*E\s*N\s*C\s*I\s*A\s+D\s*E"
    r"|^\s*(?:D\s*I\s*P\s*U\s*T\s*A\s*D\s*O\s*S|S\s*E\s*N\s*A\s*D\s*O\s*R\s*E\s*S)\s+(?:P\s*R\s*E\s*S\s*E\s*N\s*T\s*E\s*S|A\s*U\s*S\s*E\s*N\s*T\s*E\s*S))",
    re.IGNORECASE,
)

REGEX_PAGINA_INDICE_EXT = re.compile(
    r"(?:\bI\s*N\s*D\s*I?\s*C?\s*E\b|\bN\s*O\s*M\s*E\s*N\s*C\s*L\s*[AÁ]?\s*T?\s*O?\s*R?\b|"
    r"\bDIARIO\s+DE\s+SESIONES\b.*\bPeriodo\s+Legislativo\b|\bT\s*o\s*m\s*o\b.*\bI\s*N\s*D\b|"
    r"PODER\s+EJECUTIVO.*PRESIDENTE\s+DE\s+LA\s+NACI[OÓ]N)",
    re.IGNORECASE,
)

REGEX_CORTE_DEFINITIVO = re.compile(
    r"(?:[—\-]\s*Era\s+la\s+hora\s+\d|"
    r"Pasa\s+la\s+Honorable\s+C[aá]mara\s+a\s+cuarto\s+intermedio\s+a\s+la\s+hora|"
    r"queda\s+levantada\s+la\s+sesi[oó]n|"
    r"^\s*LEYES\s+SANCIONADAS\b|^\s*NOMENCL[AÁ]TOR\b|"
    r"^\s*[IÍ]NDICE\s+(?:GENERAL|ALFAB[EÉ]TICO)\b|^\s*INSERCI[OÓ]N\s+SOLICITADA\b|"
    r"^\s*RAM[OÓ]N\s+COLUMBA\b|Director\s+(?:de|del\s+Cuerpo\s+de)\s+Taqu[ií]grafos)",
    re.IGNORECASE,
)

REGEX_SECCION_NO_DISCURSIVA = re.compile(
    r"^(?:SUMARIO|ASUNTOS\s+ENTRADOS|ORDEN\s+DEL\s+D[IÍ]A|PETICIONES\s+PARTICULARES|"
    r"SOLICITUDES?\s+DE\s+PENSI[OÓ]N|COMUNICACI[OÓ]N\s+OFICIAL|Exp\.\s+\d+|"
    r"Al\s+Honorable\s+Congreso|Honorable\s+Congreso\s*:|"
    r"MENSAJES?\s+DEL\s+PODER\s+EJECUTIVO|COMUNICACIONES\s+OFICIALES|DESPACHOS?\s+DE\s+COMISI[OÓ]N|"
    r"PROYECTO\s+DE\s+(?:LEY|RESOLUCI[OÓ]N|DECLARACI[OÓ]N)|"
    r"(?:D\s*I\s*P\s*U\s*T\s*A\s*D\s*O\s*S|S\s*E\s*N\s*A\s*D\s*O\s*R\s*E\s*S)\s+(?:P\s*R\s*E\s*S\s*E\s*N\s*T\s*E\s*S|A\s*U\s*S\s*E\s*N\s*T\s*E\s*S)|"
    r"AUSENTES\s*,?\s*(?:CON|SIN)\s+AVISO)\b",
    re.IGNORECASE,
)

REGEX_SOLO_MAYUS_TITULO = re.compile(r"^[A-ZÁÉÍÓÚÑ0-9\s\.\,\-\—\º\ª\(\)]{6,}$")


def normalizar_espaciado_esp(texto: str) -> str:
    """Colapsa letras espaciadas tipo 'C A M A R A' para evaluaciones estructurales."""
    return re.sub(r"\s+", " ", texto or "").strip()


def es_ruido_de_imprenta(linea: str) -> bool:
    """Detecta encabezados repetitivos, folios sueltos y notas de pie del diario."""
    s = normalizar_espaciado_esp(linea)
    if not s:
        return True
    s_comp = re.sub(r"(?<=\b[A-ZÁÉÍÓÚÑ])\s+(?=[A-ZÁÉÍÓÚÑ]\b)", "", s)
    if REGEX_CABEZAL_INTERV.search(s) or REGEX_CABEZAL_INTERV.search(s_comp):
        return True
    if re.match(r"^[\_\-\.\s\*\|]{0,4}(?:\d{1,4}|[IVXLCDM]{1,7})[\_\-\.\s\*\|]{0,4}$", s):
        return True
    if re.match(r"^\(\d{1,2}\)\s*V[eé]ase\s+(?:p[aá]g|el\s+ap[eé]ndice|diario)", s, re.IGNORECASE):
        return True
    if re.search(r"(?:\.\s*){5,}", s):
        return True
    return False


def limpiar_linea_ocr(linea: str) -> str:
    """Limpia artefactos de bordes de columna y espacios antes de signos de puntuación."""
    if not linea:
        return ""
    t = linea.strip()
    # Quitamos bordes de filete escaneados como '[' o '|' pegados al margen izquierdo
    t = re.sub(r"^[\[\]\|¬~•\*]+\s*", "", t)
    t = re.sub(r"\s*[\|¬~•\*]+$", "", t)
    # Quitamos ']' sueltos pegados al final de palabra sin '[' previo
    if "[" not in t:
        t = re.sub(r"([a-záéíóúñA-ZÁÉÍÓÚÑ])\]+", r"\1", t)
    # Reparar abreviaturas frecuentes de orador/título dañadas por OCR
    t = re.sub(r"\bS[eo][ñf]or(es)?\b", lambda m: "Señor" + (m.group(1) or ""), t)
    t = re.sub(r"\s+([,;:.?!])", r"\1", t)
    return t.strip()


def es_tabla_numerica(linea: str) -> bool:
    """Detecta filas de planillas de presupuesto, votaciones nominales en grilla o listados."""
    s = linea.strip()
    if not s:
        return False
    pals = s.split()
    nums = sum(1 for p in pals if re.fullmatch(r"[\$\£]?[\d\.,\-%]+", p))
    if nums >= 4 and nums >= len(pals) * 0.45:
        return True
    if re.match(r"^(?:Inciso|Item|[ÍI]tem|Partida)\s+\d+", s, re.IGNORECASE) and nums >= 2:
        return True
    if re.search(r"(?:\.\s*){4,}.*\b1\b", s):
        return True
    return False


def procesar_carilla_4col(
    palabras_carilla: List[Tuple],
    x_min_esperado: float,
    x_max_esperado: float,
    alto_pag: float,
) -> Tuple[List[str], bool]:
    """
    Extrae las líneas limpias de UNA carilla respetando estrictamente sus 2 columnas
    (y manteniendo como bloque ancho completo las cabeceras de apertura antes de SUMARIO).
    Retorna `(lineas_carilla, es_indice)`.
    """
    if not palabras_carilla:
        return [], False

    lineas_prelim = _agrupar_palabras_en_lineas_visuales(palabras_carilla, tolerancia_y=4.2)
    if not lineas_prelim:
        return [], False

    texto_sup = "\n".join(ln[4] for ln in lineas_prelim if ln[1] < 140)
    texto_sup_comp = re.sub(r"(?<=\b[A-ZÁÉÍÓÚÑ])\s+(?=[A-ZÁÉÍÓÚÑ]\b)", "", texto_sup)
    if (
        REGEX_PAGINA_INDICE.search(texto_sup)
        or REGEX_PAGINA_INDICE.search(texto_sup_comp)
        or REGEX_PAGINA_INDICE_EXT.search(texto_sup)
        or REGEX_PAGINA_INDICE_EXT.search(texto_sup_comp)
    ):
        return [], True
    # También detectamos carillas compuestas mayormente por referencias de índice ('Véase ... , 123.')
    vease_hits = sum(1 for ln in lineas_prelim[:20] if "Véase " in ln[4] or re.search(r",\s*\d{2,4}\.$", ln[4]))
    if vease_hits >= 5:
        return [], True

    # Detectar zona superior de apertura a todo lo ancho (antes de la primera línea de debate)
    y_apertura_fin = 0.0
    tiene_apertura = any(
        REGEX_INICIO_APERTURA.search(re.sub(r"(?<=\b[A-ZÁÉÍÓÚÑ])\s+(?=[A-ZÁÉÍÓÚÑ]\b)", "", ln[4]))
        for ln in lineas_prelim
        if ln[1] < alto_pag * 0.55
    )
    if tiene_apertura:
        for ln in lineas_prelim:
            t_comp = re.sub(r"(?<=\b[A-ZÁÉÍÓÚÑ])\s+(?=[A-ZÁÉÍÓÚÑ]\b)", "", ln[4])
            if re.search(r"^\s*(?:SUMARIO\b|[—\-]?\s*En\s+Buenos\s+Aires\b)", t_comp, re.IGNORECASE):
                y_apertura_fin = max(y_apertura_fin, ln[1] - 1.0)
                if re.search(r"SUMARIO\b", t_comp, re.IGNORECASE):
                    y_apertura_fin = max(y_apertura_fin, ln[3] + 2.0)
                    break

    lineas_cuerpo = []
    palabras_cols = []
    lineas_apertura = []

    for ln in lineas_prelim:
        x0, y0, x1, y1, txt_raw, pals_ln = ln
        t_clean = normalizar_espaciado_esp(txt_raw)
        if not t_clean:
            continue
        # Filtrar cabezales superiores únicamente por patrón de imprenta/folio (no por largo)
        if y0 < 92 and es_ruido_de_imprenta(t_clean):
            continue
        # Folios al pie de página
        if y1 > alto_pag - 40 and re.fullmatch(r"[\-\s\_]*\d{1,4}[\-\s\_]*", t_clean):
            continue

        if tiene_apertura and y0 <= y_apertura_fin and y0 >= 85:
            lineas_apertura.append(t_clean)
            continue

        lineas_cuerpo.append(ln)
        palabras_cols.extend(pals_ln)

    lineas_salida: List[str] = []
    if lineas_apertura:
        # Conservamos solo metadatos de reunión/fecha/presidencia, omitiendo nóminas PRESENTES/AUSENTES
        en_nomina = False
        for la in lineas_apertura:
            la_comp = re.sub(r"(?<=\b[A-ZÁÉÍÓÚÑ])\s+(?=[A-ZÁÉÍÓÚÑ]\b)", "", la)
            if re.search(r"^(?:DIPUTADOS|SENADORES|MINISTROS)\s+PRESENTES|^AUSENTES\b|^SUMARIO\b", la_comp, re.IGNORECASE):
                en_nomina = True
                continue
            if en_nomina:
                continue
            lineas_salida.append(la)

    if not lineas_cuerpo:
        return lineas_salida, False

    x_div = _calcular_divisor_columnas_optimo(palabras_cols, x_min_esperado, x_max_esperado)
    pals_izq = []
    pals_der = []
    for _, _, _, _, _, pals_ln in lineas_cuerpo:
        for w in pals_ln:
            if (w[0] + w[2]) / 2.0 < x_div:
                pals_izq.append(w)
            else:
                pals_der.append(w)

    for sub in (pals_izq, pals_der):
        if not sub:
            continue
        lns_col = _agrupar_palabras_en_lineas_visuales(sub, tolerancia_y=4.2)
        for _, _, _, _, txt_ln, _ in lns_col:
            limpia = limpiar_linea_ocr(txt_ln)
            limpia = re.sub(r"^[IlfJ](?=Sr[\.,]\s+)", "", limpia)
            if limpia:
                # Si la línea anterior quedó trunca en 'Sr. X (Y).' y esta arranca con raya '—', las unimos
                if (
                    lineas_salida
                    and re.match(r"^Sr[\.,]\s+.{2,50}[\.\)]\.?$", lineas_salida[-1])
                    and re.match(r"^[—\-]+\s*", limpia)
                ):
                    lineas_salida[-1] = f"{lineas_salida[-1]} {limpia}"
                else:
                    lineas_salida.append(limpia)

    return lineas_salida, False


def extraer_paginas_4col_pdf(
    ruta_pdf: str | Path,
    pagina_inicio: int = 1,
    pagina_fin: Optional[int] = None,
) -> List[Tuple[int, List[str]]]:
    """
    Extrae páginas de un PDF con ordenamiento estricto de 4 columnas en `DOBLE_PLIEGO`.
    Retorna `[(nro_pagina_1based, [lineas...]), ...]`.
    """
    ruta = Path(ruta_pdf)
    doc = fitz.open(str(ruta))
    total_paginas = len(doc)
    inicio = max(1, pagina_inicio)
    fin = min(total_paginas, pagina_fin or total_paginas)

    # Chequeo rápido para PDFs sin capa de texto OCR (como CS_1929_TIII.pdf)
    muestra_idxs = sorted({0, total_paginas // 4, total_paginas // 2, (3 * total_paginas) // 4, total_paginas - 1})
    con_texto = any(len(doc[idx].get_text("words")) > 10 for idx in muestra_idxs if 0 <= idx < total_paginas)
    if not con_texto:
        # Verificación completa por si el texto arranca en páginas no muestreadas
        con_texto = any(len(doc[idx].get_text("words")) > 10 for idx in range(total_paginas))
    if not con_texto:
        doc.close()
        return []

    paginas_out: List[Tuple[int, List[str]]] = []
    for pno in range(inicio - 1, fin):
        page = doc[pno]
        ancho_pag = page.rect.width
        alto_pag = page.rect.height
        palabras_pag = page.get_text("words")
        if not palabras_pag:
            continue

        es_pliego_doble = ancho_pag > (alto_pag * 1.15)
        mitad = ancho_pag / 2.0
        pals_izq = []
        pals_der = []
        for w in palabras_pag:
            wx0, wy0, wx1, wy1, wtxt = w[0], w[1], w[2], w[3], w[4].strip()
            if not wtxt:
                continue
            w_mid = (wx0 + wx1) / 2.0
            if not es_pliego_doble or w_mid < mitad:
                pals_izq.append((wx0, wy0, wx1, wy1, wtxt))
            else:
                pals_der.append((wx0, wy0, wx1, wy1, wtxt))

        carillas = (
            [(pals_izq, 0.0, mitad), (pals_der, mitad, ancho_pag)]
            if es_pliego_doble
            else [(pals_izq, 0.0, ancho_pag)]
        )

        lineas_pag: List[str] = []
        for pals_c, xmin, xmax in carillas:
            if not pals_c:
                continue
            lns_c, es_indice = procesar_carilla_4col(pals_c, xmin, xmax, alto_pag)
            if not es_indice and lns_c:
                lineas_pag.extend(lns_c)

        if lineas_pag:
            paginas_out.append((pno + 1, lineas_pag))

    doc.close()
    return paginas_out


def corregir_ocr(texto: str) -> str:
    """Corrige errores recurrentes del escáner sin alterar vocabulario de 1929–1939."""
    if not texto:
        return ""
    t = texto
    t = re.sub(r"[\^\*•~¬\\|]+", " ", t)
    t = re.sub(r"\b(?:Soñor|Sofior)(es)?\b", lambda m: "Señor" + (m.group(1) or ""), t)
    t = re.sub(r"\bCánara\b", "Cámara", t)
    t = re.sub(r"\bGenoral\b", "General", t)
    t = re.sub(r"\bañrmativa\b", "afirmativa", t)
    t = re.sub(r"\bnúmoro\b", "número", t)
    t = re.sub(r"\blcy\b", "ley", t)
    t = re.sub(r"\bquo\b", "que", t)
    t = re.sub(r"\bpaTa\b", "para", t)
    t = re.sub(r"\bdo\s+(la|el|los|las|un|una|su|esta|este|ese|los)\b", r"de \1", t)
    t = re.sub(r"\bele\s+(la|los|las|su|gastos|ley|leyes)\b", r"de \1", t)
    t = re.sub(r"\bcl\s+(proyecto|país|señor|gobierno|Congreso|Estado|debate)\b", r"el \1", t)
    t = re.sub(r"\s+([,;:.?!])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t)
    return t.strip()


def reconstruir_parrafo(lineas: List[str]) -> str:
    """Une renglones sueltos de una intervención pegando palabras cortadas con guion."""
    texto_final = ""
    for linea in lineas:
        s = linea.strip()
        if not s:
            continue
        if texto_final.endswith("-") and len(texto_final) >= 2 and texto_final[-2].isalpha() and s[0].islower():
            texto_final = texto_final[:-1] + s
        elif texto_final.endswith("\xad"):
            texto_final = texto_final[:-1] + s
        else:
            texto_final += (" " + s) if texto_final else s

    texto_final = re.sub(r"\s+", " ", texto_final)
    return corregir_ocr(texto_final)


def parsear_sesiones_e_intervenciones(
    paginas_texto: List[Tuple[int, List[str]]],
    archivo: str,
    camara: str,
    anio_limpio: str,
) -> List[Dict]:
    """
    Segmenta sesiones e intervenciones descartando anexos, índices, tablas numéricas,
    encabezados de página y bloques leídos de proyectos o despachos de comisión.
    """
    sesiones_detectadas: List[Dict] = []
    sesion_actual: Optional[Dict] = None
    orador_actual: Optional[str] = None
    pagina_orador: Optional[int] = None
    texto_acumulado: List[str] = []
    modo_descarte: bool = False  # Para SUMARIO, ASUNTOS ENTRADOS, PROYECTO DE LEY, etc.

    patron_nueva_sesion = re.compile(
        r"^(?:\d+|[IVXLCDM]+)\s*[ªº°a\.\>]*\s*REUNI[OÓ]N\b|^SESI[OÓ]N\s+(?:PREPARATORIA|ORDINARIA|EXTRAORDINARIA|ESPECIAL|DE\s+PR[OÓ]RROGA|EN\s+MINOR[IÍ]A|DE\b)",
        re.IGNORECASE,
    )
    patron_fecha = re.compile(
        r"(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)\s+(?:de\s+)?(\d{1,2})\s+de\s+(\d{4})",
        re.IGNORECASE,
    )
    patron_fecha_apertura = re.compile(
        r"(ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|SETIEMBRE|OCTUBRE|NOVIEMBRE|DICIEMBRE)\s+(\d{1,2})\s+DE\s+(\d{4})",
        re.IGNORECASE,
    )
    # Solo turnos reales de habla parlamentaria ("Sr. Apellido. —", "Sr. Presidente (X). —", etc.)
    # Excluye encabezados de cartas/peticiones tipo "Señor presidente: ..."
    patron_orador = re.compile(
        r"^Sr[\.,]\s+([A-ZÁÉÍÓÚÑa-záéíóúñ\'\.\-\s\(\)]+?)\s*(?:\.\s*[—\-]+|\s*[—\-]+)\s*(.*)$"
    )
    patron_fin_lectura = re.compile(
        r"^(?:Sr[\.,]\s+[A-ZÁÉÍÓÚÑ]|—\s*(?:En\s+discusión|Está\s+en\s+consideración|Se\s+va\s+a\s+votar|Aprobado|Sin\s+observaciones))"
    )

    meses = {
        "enero": "01", "febrero": "02", "marzo": "03", "abril": "04",
        "mayo": "05", "junio": "06", "julio": "07", "agosto": "08",
        "septiembre": "09", "setiembre": "09", "octubre": "10",
        "noviembre": "11", "diciembre": "12",
    }

    def _cerrar_orador():
        nonlocal orador_actual, pagina_orador, texto_acumulado
        if sesion_actual and orador_actual:
            txt = reconstruir_parrafo(texto_acumulado)
            if len(re.sub(r"[^A-Za-zÁÉÍÓÚÑáéíóúñ]", "", txt)) >= 2:
                sesion_actual["intervenciones"].append({
                    "orador": orador_actual,
                    "nro_pagina": pagina_orador,
                    "texto": txt,
                })
        orador_actual = None
        pagina_orador = None
        texto_acumulado = []

    for nro_pag, lineas in paginas_texto:
        for linea_raw in lineas:
            linea = normalizar_espaciado_esp(linea_raw)
            if not linea or es_ruido_de_imprenta(linea):
                continue

            # Corte definitivo al finalizar debate o al empezar apéndices
            if REGEX_CORTE_DEFINITIVO.search(linea):
                if orador_actual:
                    # Conservamos hasta antes de Era la hora / cuarto intermedio / anexo
                    antes = REGEX_CORTE_DEFINITIVO.split(linea, maxsplit=1)[0].strip()
                    if antes:
                        texto_acumulado.append(antes)
                _cerrar_orador()
                modo_descarte = True
                continue

            if patron_nueva_sesion.search(linea):
                _cerrar_orador()
                if sesion_actual and sesion_actual["intervenciones"]:
                    sesiones_detectadas.append(sesion_actual)
                sesion_actual = {
                    "archivo": archivo,
                    "tipo_sesion": "Ordinaria",
                    "camara": camara,
                    "fecha": f"{anio_limpio}-01-01",
                    "intervenciones": [],
                }
                modo_descarte = False
                continue

            if not sesion_actual:
                continue

            if sesion_actual["fecha"].endswith("-01-01"):
                mf = patron_fecha.search(linea) or patron_fecha_apertura.search(linea)
                if mf:
                    mes = meses.get(mf.group(1).lower(), "01")
                    dia = mf.group(2).zfill(2)
                    anio_f = mf.group(3)
                    sesion_actual["fecha"] = f"{anio_f}-{mes}-{dia}"

            # Regla de entrada al bloque no discursivo (SUMARIO, ASUNTOS ENTRADOS, PROYECTO DE LEY, —Se lee:)
            if REGEX_SECCION_NO_DISCURSIVA.search(linea) or re.match(
                r"^[—\-]?\s*Se\s+lee\s*:|^(?:Honorable\s+Cámara\s*:?\s*)?Vuestra\s+Comisión\s+de\b|"
                r"^El\s+Senado\s+y\s+Cámara\s+de\s+Diputados.*sancionan\s+con\s+fuerza\s+de\s+LEY\b",
                linea,
                re.IGNORECASE,
            ):
                _cerrar_orador()
                modo_descarte = True
                continue

            # Detección de cambio de orador: solo válido si no estamos dentro de un índice/ley sancionada
            match_orador = patron_orador.match(linea)
            if match_orador:
                cand_orador = match_orador.group(1).strip()
                # Descartar falsos positivos de firmas de proyectos o nóminas si el nombre es larguísimo
                if len(cand_orador.split()) <= 5 and not es_tabla_numerica(linea):
                    _cerrar_orador()
                    modo_descarte = False
                    orador_actual = cand_orador
                    pagina_orador = nro_pag
                    resto = match_orador.group(2).strip()
                    if resto:
                        texto_acumulado.append(resto)
                    continue

            if modo_descarte:
                if patron_fin_lectura.match(linea):
                    modo_descarte = False
                continue

            if orador_actual:
                if es_tabla_numerica(linea):
                    continue
                if len(linea) > 15 and REGEX_SOLO_MAYUS_TITULO.match(linea) and not any(c in linea for c in ("?", "!")):
                    continue
                texto_acumulado.append(linea)

    _cerrar_orador()
    if sesion_actual and sesion_actual["intervenciones"]:
        sesiones_detectadas.append(sesion_actual)

    return sesiones_detectadas


# ---------------------------------------------------------------------------
# Integración 3NF con Supabase (solo cuando se ejecuta sin --dry-run)
# ---------------------------------------------------------------------------
CACHE_PERSONAS: List[Dict] = []
ID_GENERICO_NO_IDENTIFICADO: Optional[int] = None


def inicializar_cache_3nf(supabase_client) -> None:
    """Descarga el catálogo 3NF de `personas` una sola vez para mapear oradores."""
    global CACHE_PERSONAS, ID_GENERICO_NO_IDENTIFICADO
    CACHE_PERSONAS = []
    ID_GENERICO_NO_IDENTIFICADO = None

    print("-> Sincronizando catálogo de personas (3NF) desde Supabase...")
    res = supabase_client.table("personas").select("id_persona, nombre_completo, apellido").execute()
    for row in res.data or []:
        nom_comp = str(row.get("nombre_completo") or "")
        ap = (row.get("apellido") or nom_comp.split(",")[0]).strip().lower()
        CACHE_PERSONAS.append({"id": row["id_persona"], "apellido": ap, "completo": nom_comp.lower()})
        if "NO IDENTIFICADO" in nom_comp.upper():
            ID_GENERICO_NO_IDENTIFICADO = row["id_persona"]

    if not ID_GENERICO_NO_IDENTIFICADO:
        ins = supabase_client.table("personas").insert({
            "nombre": "FUNCIONARIO",
            "apellido": "NO IDENTIFICADO",
            "nombre_completo": "NO IDENTIFICADO / FUNCIONARIO",
        }).execute()
        ID_GENERICO_NO_IDENTIFICADO = ins.data[0]["id_persona"]


def buscar_persona_segura(orador_crudo: str) -> Optional[int]:
    """Asocia un orador extraído del OCR con su `id_persona` usando similitud por apellido."""
    limpio = re.sub(r"\(.*?\)", "", orador_crudo or "").strip().lower()
    if not limpio:
        return ID_GENERICO_NO_IDENTIFICADO
    apellidos = [p["apellido"] for p in CACHE_PERSONAS if p["apellido"]]
    matches = difflib.get_close_matches(limpio, apellidos, n=1, cutoff=0.78)
    if matches:
        elegido = matches[0]
        for p in CACHE_PERSONAS:
            if p["apellido"] == elegido:
                return p["id"]
    return ID_GENERICO_NO_IDENTIFICADO


def procesar_y_subir(ruta_raiz: str) -> None:
    """Recorre tomos en Drive/local, extrae en 4 columnas e inserta en el esquema 3NF."""
    from database_connection import supabase

    inicializar_cache_3nf(supabase)

    for dir_actual, _, archivos in os.walk(ruta_raiz):
        carpeta = os.path.basename(dir_actual).strip()
        m_anio = re.search(r"(19[23]\d)", carpeta)
        anio = m_anio.group(1) if m_anio else "1930"

        for archivo in sorted(archivos):
            if not archivo.lower().endswith(".pdf"):
                continue
            archivo_upper = archivo.upper()
            if archivo_upper.startswith("CS") or archivo_upper.startswith("DSS"):
                camara = "Senadores"
            elif archivo_upper.startswith("CD"):
                camara = "Diputados"
            else:
                continue

            codigo_tomo = Path(archivo).stem
            check = supabase.table("tomos_diarios_sesiones").select("id_tomo").eq("codigo_tomo", codigo_tomo).execute()
            id_tomo = check.data[0]["id_tomo"] if check.data else None
            if id_tomo:
                ya_ses = supabase.table("sesiones").select("id_sesion").eq("id_tomo", id_tomo).limit(1).execute()
                if ya_ses.data:
                    print(f"[*] Saltando: {archivo} (ya cargado en 3NF)")
                    continue
            else:
                ins_tomo = supabase.table("tomos_diarios_sesiones").insert({
                    "codigo_tomo": codigo_tomo,
                    "camara": camara,
                    "anio_legislativo": int(anio),
                    "numero_tomo": "TI",
                    "archivo_pdf_origen": archivo,
                }).execute()
                id_tomo = ins_tomo.data[0]["id_tomo"]

            ruta_pdf = os.path.join(dir_actual, archivo)
            print(f"\nLeyendo 4 columnas: {archivo} | Cámara: {camara} | Año: {anio}")
            paginas = extraer_paginas_4col_pdf(ruta_pdf)
            if not paginas:
                print(f"   [!] {archivo}: sin capa de texto OCR detectable. Omitiendo.")
                continue

            sesiones = parsear_sesiones_e_intervenciones(paginas, archivo, camara, anio)
            for idx_s, s in enumerate(sesiones, start=1):
                if not s["intervenciones"]:
                    continue
                res_ses = supabase.table("sesiones").insert({
                    "id_tomo": id_tomo,
                    "numero_reunion": idx_s,
                    "fecha_exacta": s["fecha"],
                    "tipo_sesion": s["tipo_sesion"],
                }).execute()
                id_sesion = res_ses.data[0]["id_sesion"]

                lote_dialogos = []
                for idx_i, inter in enumerate(s["intervenciones"], start=1):
                    lote_dialogos.append({
                        "id_sesion": id_sesion,
                        "id_persona": buscar_persona_segura(inter["orador"]),
                        "orden_dialogo": idx_i,
                        "nro_pagina": inter["nro_pagina"],
                        "nombre_extraido_ocr": inter["orador"],
                        "texto_canonico": inter["texto"],
                    })
                for i in range(0, len(lote_dialogos), 300):
                    supabase.table("intervenciones").insert(lote_dialogos[i : i + 300]).execute()


def ejecutar_dry_run(rutas_pdf: List[str]) -> None:
    """Verifica el extractor de 4 columnas localmente sobre los PDFs indicados sin tocar la BD."""
    for ruta_str in rutas_pdf:
        ruta = Path(ruta_str)
        if not ruta.exists():
            print(f"[!] No existe: {ruta}")
            continue
        nombre = ruta.name
        up = nombre.upper()
        camara = "Senadores" if (up.startswith("CS") or up.startswith("DSS")) else "Diputados"
        m_a = re.search(r"(19[23]\d)", up)
        anio = m_a.group(1) if m_a else "1937"

        t0 = time.perf_counter()
        paginas = extraer_paginas_4col_pdf(ruta)
        dt = time.perf_counter() - t0
        if not paginas:
            print(f"\n[DRY-RUN] {nombre}: 0 páginas con capa de texto OCR ({dt:.1f}s). Salteado sin errores.")
            continue

        sesiones = parsear_sesiones_e_intervenciones(paginas, nombre, camara, anio)
        todas = [inter for s in sesiones for inter in s["intervenciones"]]
        con_basura = sum(
            1 for it in todas
            if re.search(
                r"DIPUTADOS PRESENTES|SENADORES PRESENTES|LEYES SANCIONADAS|NOMENCL[AÁ]TOR|INSERCI[OÓ]N SOLICITADA|RAM[OÓ]N COLUMBA|PROYECTO DE LEY\s+El Senado y C[aá]mara",
                it["texto"],
                re.IGNORECASE,
            )
        )
        max_len = max((len(it["texto"]) for it in todas), default=0)
        print(
            f"\n[DRY-RUN] {nombre} ({len(paginas)} pág. con texto, {dt:.1f}s): "
            f"{len(sesiones)} sesiones | {len(todas)} intervenciones | max_chars={max_len} | fuga_basura={con_basura}"
        )
        for sample in todas[:5]:
            print(f"   p.{sample['nro_pagina']} | {sample['orador']}: {sample['texto'][:140]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extractor 4-columnas de intervenciones parlamentarias (1929–1939)")
    parser.add_argument("--dry-run", nargs="+", help="Probar extracción local sin escribir en Supabase")
    parser.add_argument("--fuentes", default=r"G:\Mi unidad\Fuentes", help="Carpeta raíz de PDFs")
    args = parser.parse_args()

    if args.dry_run:
        ejecutar_dry_run(args.dry_run)
    else:
        procesar_y_subir(args.fuentes)
