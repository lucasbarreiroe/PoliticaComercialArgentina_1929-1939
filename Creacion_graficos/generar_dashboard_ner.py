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
import csv
import json
import argparse
from collections import Counter
from typing import Dict, List, Optional, Tuple
import pandas as pd

try:
    import pymupdf as fitz
except ImportError:
    fitz = None

try:
    import pdfplumber
except ImportError:
    pdfplumber = None

try:
    from PyPDF2 import PdfReader
except ImportError:
    PdfReader = None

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

ARCHIVO_PDF_TEMAS_DEFAULT: str = os.path.join(
    RUTA_PADRE,
    "Lista temas para delimitar intervenciones de política comercial en general.pdf",
)

# Términos genéricos demasiado amplios al usarse sueltos (se mantienen en frases compuestas)
PALABRAS_EXCLUIDAS_GENERICAS = {"internacional", "internacionales"}

# Lista canónica exacta del archivo "Lista temas para delimitar intervenciones de política comercial en general.pdf"
# más sus variaciones morfológicas directas (singular/plural y femenino/masculino), excluyendo "internacional" suelta.
PALABRAS_DEFAULT_COMERCIO_EXTERIOR: List[str] = [
    "política comercial",
    "políticas comerciales",
    "política mercantil",
    "comercio",
    "comercio exterior",
    "comercio externo",
    "comerciales",
    "comercial",
    "exportaciones",
    "importaciones",
    "exportación",
    "importación",
    "aranceles",
    "arancel",
    "intercambio mercantil",
    "relaciones económicas internacionales",
    "relaciones comerciales internacionales",
    "relaciones mercantiles internacionales",
    "relaciones económicas externas",
    "relaciones comerciales externas",
    "relaciones mercantiles externas",
    "vínculos económicos internacionales",
    "vínculos comerciales internacionales",
    "vínculos mercantiles internacionales",
    "vínculos económicos externos",
    "vínculos comerciales externos",
    "vínculos mercantiles externos",
    "lazos económicos internacionales",
    "lazos comerciales internacionales",
    "lazos mercantiles internacionales",
    "lazos económicos externos",
    "lazos comerciales externos",
    "lazos mercantiles externos",
    "lazo económico internacional",
    "lazo comercial internacional",
    "lazo mercantil internacional",
    "lazo económico externo",
    "lazo comercial externo",
    "lazo mercantil externo",
    "pactos comerciales",
    "pacto comercial",
    "tratado de comercio",
    "tratados de comercio",
    "acuerdos comerciales",
    "acuerdos de comercio",
    "acuerdo comercial",
    "acuerdo de comercio",
    "para-arancelaria",
    "para-arancelario",
    "paraarancelaria",
    "paraarancelario",
    "balanza comercial",
    "balanza de comercio",
    "balanza mercantil",
    "déficit comercial",
    "superávit comercial",
    "saldo comercial",
    "discriminación arancelaria",
    "discriminación comercial",
    "economía internacional",
    "economía mundial",
    "globalización",
    "mundialización",
]


def _singularizar_frase_lazo(frase_lazos: str) -> str:
    """Convierte variantes plurales 'lazos ...' a singular manteniendo concordancia."""
    reemplazos = [
        (r"\blazos\b", "lazo"),
        (r"\becon[oó]micos\b", "económico"),
        (r"\becon[oó]micas\b", "económica"),
        (r"\bcomerciales\b", "comercial"),
        (r"\bmercantiles\b", "mercantil"),
        (r"\binternacionales\b", "internacional"),
        (r"\bexternos\b", "externo"),
        (r"\bexternas\b", "externa"),
    ]
    res = frase_lazos
    for pat, rep in reemplazos:
        res = re.sub(pat, rep, res, flags=re.IGNORECASE)
    return res


def _extraer_texto_archivo_palabras(ruta: str) -> str:
    """Lee el contenido textual de un PDF o archivo de texto plano/CSV con términos."""
    ext = os.path.splitext(ruta)[1].lower()
    if ext == ".pdf":
        if fitz is not None:
            doc = fitz.open(ruta)
            txt = "\n".join(page.get_text("text") for page in doc)
            doc.close()
            return txt
        if pdfplumber is not None:
            with pdfplumber.open(ruta) as pdf:
                return "\n".join((p.extract_text() or "") for p in pdf.pages)
        if PdfReader is not None:
            reader = PdfReader(ruta)
            return "\n".join((p.extract_text() or "") for p in reader.pages)
        raise RuntimeError("No hay librería PDF disponible (pymupdf, pdfplumber o PyPDF2).")
    with open(ruta, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


_EQUIVALENCIAS_DISPLAY_PDF = {
    "politicas comerciales": "políticas comerciales",
}

_SINGULAR_DIRECTO_PLURAL_PDF = {
    "aranceles": "arancel",
    "comerciales": "comercial",
}


def cargar_palabras_desde_archivo(
    ruta_archivo: Optional[str] = None,
) -> List[str]:
    """
    Carga la lista de palabras/expresiones desde PDF/TXT (por defecto
    `Lista temas para delimitar intervenciones de política comercial en general.pdf`),
    expandiendo directivas (`idem palabras lazo/s`, `para-arancelaria/o`), incorporando
    las variaciones morfológicas directas de las palabras listadas (singular/plural) y
    filtrando palabras genéricas sueltas (`internacional`).
    """
    ruta = ruta_archivo or ARCHIVO_PDF_TEMAS_DEFAULT

    terminos: List[str] = []
    bloque_vinculos: List[str] = []
    vistos_norm = set()

    def _agregar(term: str) -> None:
        t = re.sub(r"\s+", " ", term.strip())
        if not t:
            return
        tnorm = normalizar_texto_busqueda(t)
        if not tnorm or tnorm in PALABRAS_EXCLUIDAS_GENERICAS:
            return
        t = _EQUIVALENCIAS_DISPLAY_PDF.get(t.lower(), t)
        if tnorm not in vistos_norm:
            vistos_norm.add(tnorm)
            terminos.append(t)

    leido_desde_archivo = False
    if ruta and os.path.exists(ruta):
        try:
            texto = _extraer_texto_archivo_palabras(ruta)
            for raw_line in texto.splitlines():
                ln = re.sub(r"^[\●\•\-\*\▪\uf0b7\s]+", "", raw_line).strip()
                if not ln:
                    continue
                low = ln.lower()

                if re.match(r"^idem\s+palabras?\s+lazo/s\b", low):
                    base_vinc = bloque_vinculos or [t for t in terminos if re.match(r"^v[ií]nculos\b", t, re.I)]
                    for v in base_vinc:
                        pl = re.sub(r"^v[ií]nculos\b", "lazos", v, flags=re.I)
                        _agregar(pl)
                    for v in base_vinc:
                        sg = _singularizar_frase_lazo(re.sub(r"^v[ií]nculos\b", "lazos", v, flags=re.I))
                        _agregar(sg)
                    continue

                m_ao = re.match(r"^(.+?)a/o$", ln, flags=re.I)
                if m_ao:
                    raiz = m_ao.group(1)
                    _agregar(f"{raiz}a")
                    _agregar(f"{raiz}o")
                    continue

                _agregar(ln)
                if low in _SINGULAR_DIRECTO_PLURAL_PDF:
                    _agregar(_SINGULAR_DIRECTO_PLURAL_PDF[low])
                if re.match(r"^v[ií]nculos\b", low):
                    bloque_vinculos.append(ln)
            leido_desde_archivo = bool(terminos)
        except Exception as exc:
            print(f"[!] No se pudo leer '{ruta}' ({exc}). Se usa la lista canónica en memoria.")

    if not leido_desde_archivo:
        for base_item in PALABRAS_DEFAULT_COMERCIO_EXTERIOR:
            _agregar(base_item)

    return terminos if terminos else list(PALABRAS_DEFAULT_COMERCIO_EXTERIOR)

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


_PREPOSICIONES_INVARIABLES = {
    "para", "como", "ante", "bajo", "hacia", "hasta", "sobre", "entre", "desde", "segun", "contra"
}


def _clave_stem_basica(norm_str: str) -> Tuple[str, ...]:
    """Reduce cada token de una frase normalizada a su raíz básica singular."""
    stems = []
    for w in norm_str.split():
        if len(w) <= 3 or w in _PREPOSICIONES_INVARIABLES or w.endswith(("is", "us", "ss")):
            stems.append(w)
        elif w.endswith(("as", "os")):
            stems.append(w[:-1])
        elif w.endswith("es") and len(w) > 4 and w[-3] in "lnrdjzs":
            stems.append(w[:-2])
        elif w.endswith("ces") and len(w) > 5:
            stems.append(w[:-3] + "z")
        elif w.endswith("s"):
            stems.append(w[:-1])
        else:
            stems.append(w)
    return tuple(stems)


def _patron_y_prefiltro_termino(
    norm: str,
    permitir_variacion_numero: bool = True,
) -> Tuple[re.Pattern, str]:
    """
    Construye el patrón regex sobre texto normalizado y selecciona una subcadena literal
    garantizada (prefiltro en C) para acelerar el barrido sobre 64.636 intervenciones.
    Si `permitir_variacion_numero` es True, contempla automáticamente singular y plural
    de cada palabra de 4+ letras tanto si el término fue ingresado en singular como en plural.
    """
    tokens = [t for t in norm.split() if t]
    if not tokens:
        return re.compile(r"^\b$"), ""

    if not permitir_variacion_numero:
        patron = construir_patron_termino_normalizado(norm, permitir_plural=False)
        return patron, max(tokens, key=len)

    partes_regex: List[str] = []
    bases_literales: List[str] = []

    for tok in tokens:
        if len(tok) >= 4 and tok.isalpha() and tok not in _PREPOSICIONES_INVARIABLES:
            if not tok.endswith("s"):
                if tok.endswith("z"):
                    base = tok[:-1]
                    partes_regex.append(rf"{re.escape(base)}(?:z|ces)")
                else:
                    base = tok
                    partes_regex.append(rf"{re.escape(tok)}(?:s|es)?")
                bases_literales.append(base)
            elif tok.endswith(("is", "us", "ss")):
                bases_literales.append(tok)
                partes_regex.append(re.escape(tok))
            elif tok.endswith("es") and len(tok) > 4 and tok[-3] in "lnrdjz":
                base = tok[:-2]
                bases_literales.append(base)
                partes_regex.append(rf"{re.escape(base)}(?:es)?")
            elif tok.endswith("ces") and len(tok) > 5:
                base = tok[:-3]
                bases_literales.append(base)
                partes_regex.append(rf"{re.escape(base)}(?:z|ces)")
            elif len(tok) > 4:
                base = tok[:-1]
                bases_literales.append(base)
                partes_regex.append(rf"{re.escape(base)}s?")
            else:
                bases_literales.append(tok)
                partes_regex.append(re.escape(tok))
        else:
            bases_literales.append(tok)
            partes_regex.append(re.escape(tok))

    patron = re.compile(r"\b" + r"\s+".join(partes_regex) + r"\b")
    prefiltro = max(bases_literales, key=len) if bases_literales else norm
    return patron, prefiltro


def normalizar_lista_palabras(lista_palabras: List[str]) -> List[Dict[str, object]]:
    """
    Depura y normaliza la lista de palabras o frases a buscar en el corpus.
    Si coexisten explícitamente formas singular y plural (ej. 'política comercial' y
    'políticas comerciales', o 'exportación' y 'exportaciones'), usa coincidencia exacta por
    forma para evitar duplicar conteos. Si un término viene en una sola forma (singular o
    plural, p. ej. 'comercio' o 'relaciones económicas internacionales'), contempla
    automáticamente ambas variantes singular/plural.
    """
    preliminares: List[Tuple[str, str, Tuple[str, ...]]] = []
    vistos = set()
    stem_counts: Counter = Counter()

    for item in lista_palabras:
        if not item or not str(item).strip():
            continue
        etiqueta = re.sub(r"\s+", " ", str(item).strip())
        norm = normalizar_texto_busqueda(etiqueta)
        if not norm or norm in vistos or norm in PALABRAS_EXCLUIDAS_GENERICAS:
            continue
        vistos.add(norm)
        stem = _clave_stem_basica(norm)
        stem_counts[stem] += 1
        preliminares.append((etiqueta, norm, stem))

    resultado: List[Dict[str, object]] = []
    for etiqueta, norm, stem in preliminares:
        tiene_par_singular_plural = stem_counts[stem] > 1
        patron, prefiltro = _patron_y_prefiltro_termino(
            norm, permitir_variacion_numero=not tiene_par_singular_plural
        )

        resultado.append({
            "etiqueta": etiqueta,
            "normalizado": norm,
            "patron": patron,
            "prefiltro": prefiltro,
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


def _clasificar_actor_no_identificado(txt_norm: str, txt_orig: str = "") -> Tuple[str, str, str]:
    """
    Cuando una intervención figura sin legislador individual asignado, distingue si
    corresponde a Presidencia/Secretaría Parlamentaria o a un Mensaje/Ministro del Poder Ejecutivo.
    Prioriza los encabezados iniciales explícitos antes de inspeccionar palabras del cuerpo del texto.
    """
    inicio_norm = normalizar_texto_busqueda(str(txt_orig or "")[:140]) or txt_norm[:140]
    if (
        inicio_norm.startswith("sr presidente")
        or inicio_norm.startswith("senor presidente")
        or inicio_norm.startswith("sr secretario")
        or inicio_norm.startswith("varios senores")
    ):
        return (
            "Presidencia / Secretaría Parlamentaria",
            "Autoridad de Cámara / Secretaría",
            "Institucional (Recinto)",
        )
    if inicio_norm.startswith("sr ministro") or inicio_norm.startswith("sr ministra") or inicio_norm.startswith("senor ministro"):
        return (
            "Poder Ejecutivo / Ministerio",
            "Poder Ejecutivo Nacional",
            "Gabinete Nacional",
        )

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
    max_caracteres_extracto: int = 420
) -> Dict:
    """
    Filtra y analiza el DataFrame enriquecido de intervenciones a partir de `lista_palabras`.
    Devuelve la estructura completa de intervenciones, textos completos para ficha documental,
    metadatos adicionales para exportación CSV, leyes tratadas, sesiones, provincias, partidos y
    entidades NER lista para renderizar en el dashboard autocontenido.
    """
    terminos_info = normalizar_lista_palabras(lista_palabras)
    if not terminos_info:
        raise ValueError("La lista de palabras recibida está vacía o no contiene términos válidos.")

    if "texto_normalizado" not in df.columns:
        df = df.copy()
        df["texto_normalizado"] = df["texto_final"].apply(normalizar_texto_busqueda)

    print(f"[+] Buscando {len(terminos_info)} términos normalizados sobre {len(df):,d} intervenciones...")

    registros_dashboard = []
    textos_completos: Dict[int, str] = {}
    csv_extra_meta: Dict[int, Dict[str, str]] = {}
    frecuencia_terminos_global = Counter()
    menciones_terminos_global = Counter()

    for row in df.itertuples(index=False):
        txt_norm = getattr(row, "texto_normalizado", "") or ""
        if not txt_norm:
            continue

        terminos_hallados = []
        menciones_en_discurso = {}

        for t_item in terminos_info:
            if t_item["prefiltro"] not in txt_norm:
                continue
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

        id_int = int(getattr(row, "id_intervencion"))
        txt_orig = str(getattr(row, "texto_final", "") or "").strip()
        extracto = _extraer_ventana_contexto(txt_orig, terminos_hallados, max_chars=max_caracteres_extracto)
        textos_completos[id_int] = txt_orig
        csv_extra_meta[id_int] = {
            "tipo_sesion": str(getattr(row, "tipo_sesion", "") or "Ordinaria"),
            "codigo_tomo": str(getattr(row, "codigo_tomo", "") or "S/D"),
        }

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

        # Datos de orador, partido, coalición, provincia y observaciones
        parl_str = str(getattr(row, "nombre_parl", "No Identificado"))
        partido_str = str(getattr(row, "partido", "No Identificado"))
        coalicion_str = str(getattr(row, "coalicion", "Sin Especificar") or "Sin Especificar")
        obs_str = str(getattr(row, "observaciones", "") or "").strip()
        prov_str = str(getattr(row, "provincia", "No Identificada"))
        rol_str = str(getattr(row, "rol", "Legislador"))

        if "NO IDENTIFICADO" in parl_str.upper() or parl_str == "No Identificado":
            parl_str, partido_str, prov_str = _clasificar_actor_no_identificado(txt_norm, txt_orig)
            coalicion_str = (
                "Poder Ejecutivo Nacional"
                if "Poder Ejecutivo" in parl_str
                else "Institucional (Recinto)"
            )
            obs_str = ""

        registros_dashboard.append({
            "id": id_int,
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
            "coalicion": coalicion_str,
            "obs": obs_str,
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
        "textos_completos": textos_completos,
        "csv_extra_meta": csv_extra_meta,
    }


def exportar_tabla_csv_intervenciones(df: pd.DataFrame, ruta_csv: str) -> str:
    """
    Exporta una tabla analítica en CSV (UTF-8 con BOM) sobre TODA la base de datos
    depurada de intervenciones (1929–1939), con los metadatos normalizados del orador,
    sesión, archivo y el texto completo de cada intervención.
    """
    columnas = [
        "id_intervencion",
        "parlamentario",
        "partido_politico",
        "coalicion",
        "provincia",
        "observaciones_padron",
        "camara",
        "rol",
        "anio",
        "fecha",
        "sesion",
        "tipo_sesion",
        "codigo_tomo",
        "archivo",
        "nro_pagina",
        "intervencion",
    ]

    filas_out = []
    for row in df.itertuples(index=False):
        id_int = int(getattr(row, "id_intervencion"))
        txt_orig = str(getattr(row, "texto_final", "") or "").strip()
        txt_norm = str(getattr(row, "texto_normalizado", "") or "")
        fecha_str = str(getattr(row, "fecha_sesion", getattr(row, "fecha", "")))
        anio_int = int(getattr(row, "anio"))
        camara_str = str(getattr(row, "camara", "Diputados"))
        sesion_unica = str(getattr(row, "sesion_label", f"Sesión #{getattr(row, 'id_sesion', '')}"))
        tipo_ses = str(getattr(row, "tipo_sesion", "") or "Ordinaria")
        cod_tomo = str(getattr(row, "codigo_tomo", "") or "S/D")
        archivo_str = str(getattr(row, "archivo_sesion", "Sin archivo"))
        pag_int = int(getattr(row, "nro_pagina", 1) or 1)

        parl_str = str(getattr(row, "nombre_parl", "No Identificado"))
        partido_str = str(getattr(row, "partido", "No Identificado"))
        coalicion_str = str(getattr(row, "coalicion", "Sin Especificar") or "Sin Especificar")
        obs_str = str(getattr(row, "observaciones", "") or "").strip()
        prov_str = str(getattr(row, "provincia", "No Identificada"))
        rol_str = str(getattr(row, "rol", "Legislador"))

        if "NO IDENTIFICADO" in parl_str.upper() or parl_str == "No Identificado":
            parl_str, partido_str, prov_str = _clasificar_actor_no_identificado(txt_norm, txt_orig)
            coalicion_str = (
                "Poder Ejecutivo Nacional"
                if "Poder Ejecutivo" in parl_str
                else "Institucional (Recinto)"
            )
            obs_str = ""

        filas_out.append((
            (fecha_str, pag_int, id_int),
            [
                id_int,
                parl_str,
                partido_str,
                coalicion_str,
                prov_str,
                obs_str,
                camara_str,
                rol_str,
                anio_int,
                fecha_str,
                sesion_unica,
                tipo_ses,
                cod_tomo,
                archivo_str,
                pag_int,
                txt_orig,
            ],
        ))

    filas_out.sort(key=lambda item: item[0])

    os.makedirs(os.path.dirname(os.path.abspath(ruta_csv)), exist_ok=True)
    with open(ruta_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(columnas)
        for _, fila in filas_out:
            writer.writerow(fila)

    print(f"[OK] Tabla CSV completa exportada: '{ruta_csv}' ({len(filas_out):,d} filas · {len(columnas)} columnas)")
    return ruta_csv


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

    datos_html = {k: v for k, v in datos_dashboard.items() if k != "csv_extra_meta"}
    payload_js = json.dumps(datos_html, ensure_ascii=False)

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
      max-width: 920px;
      width: 100%;
      max-height: 90vh;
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
      white-space: pre-wrap;
      max-height: 52vh;
      overflow-y: auto;
    }}

    /* Menús desplegables independientes por gráfico */
    .chart-dim-dropdowns {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }}

    .cf-dd-wrap {{
      position: relative;
      display: inline-block;
    }}

    .cf-dd-btn {{
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 4px 9px;
      font-size: 11px;
      font-weight: 600;
      color: var(--text-main);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      white-space: nowrap;
      transition: border-color 0.12s, background-color 0.12s, box-shadow 0.12s;
    }}

    .cf-dd-btn:hover {{
      border-color: #94a3b8;
      background: #f8fafc;
    }}

    .cf-dd-btn.is-filtered {{
      border-color: #1d4ed8;
      background: #eff6ff;
      color: #1e3a8a;
      font-weight: 700;
    }}

    .cf-dd-panel {{
      position: absolute;
      top: calc(100% + 4px);
      left: 0;
      width: 320px;
      max-width: 90vw;
      background: #ffffff;
      border: 1px solid var(--border);
      border-radius: var(--radius-md);
      box-shadow: var(--shadow-pop);
      z-index: 85;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}

    .cf-dd-panel.align-right {{
      left: auto;
      right: 0;
    }}

    .cf-dd-otros-bar {{
      padding: 6px 10px;
      background: #f8fafc;
      border-bottom: 1px solid var(--border-light);
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      font-weight: 600;
      color: var(--text-secondary);
      cursor: pointer;
    }}

    .cf-dd-otros-bar input {{
      accent-color: var(--primary);
      cursor: pointer;
    }}

    .cf-swatch-dot {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      flex-shrink: 0;
    }}

    /* Pestaña 1: Constructor de Gráficos a Pedido y Vista Rápida */
    .preset-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 12px;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border-light);
    }}

    .preset-pill {{
      background: var(--bg-subtle);
      border: 1px solid var(--border);
      color: var(--text-secondary);
      border-radius: 6px;
      padding: 5px 10px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.14s ease;
    }}

    .preset-pill:hover {{
      background: var(--primary-light);
      border-color: #93c5fd;
      color: var(--primary);
    }}

    .preset-pill.active {{
      background: var(--primary);
      border-color: var(--primary);
      color: #ffffff;
    }}

    .chart-builder-toolbar {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
      gap: 10px;
      align-items: end;
      background: var(--bg-subtle);
      border: 1px solid var(--border-light);
      border-radius: var(--radius-md);
      padding: 12px;
      margin-bottom: 12px;
    }}

    .chart-builder-actions {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 10px;
    }}

    .chart-checkbox-label {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      font-weight: 600;
      color: var(--text-secondary);
      cursor: pointer;
      user-select: none;
    }}

    .chart-checkbox-label input {{
      accent-color: var(--primary);
      width: 14px;
      height: 14px;
      cursor: pointer;
    }}

    .chart-stage {{
      background: #ffffff;
      border: 1px solid var(--border-light);
      border-radius: var(--radius-md);
      padding: 12px;
      position: relative;
      overflow-x: auto;
    }}

    .legend-wrap {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px 14px;
      margin-top: 10px;
      padding-top: 8px;
      border-top: 1px solid var(--border-light);
      justify-content: center;
    }}

    .legend-item {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 11.5px;
      font-weight: 600;
      color: var(--text-secondary);
      cursor: pointer;
      padding: 2px 6px;
      border-radius: 4px;
      transition: background 0.12s, opacity 0.12s;
      user-select: none;
    }}

    .legend-item:hover {{
      background: var(--bg-subtle);
    }}

    .legend-item.muted {{
      opacity: 0.38;
      text-decoration: line-through;
    }}

    .legend-swatch {{
      width: 11px;
      height: 11px;
      border-radius: 3px;
      flex-shrink: 0;
    }}

    .charts-quad-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
      gap: 14px;
    }}

    .quad-card {{
      background: #ffffff;
      border: 1px solid var(--border-light);
      border-radius: var(--radius-lg);
      padding: 14px;
      box-shadow: var(--shadow-sm);
      display: flex;
      flex-direction: column;
      gap: 8px;
      position: relative;
      overflow: visible;
    }}

    .quad-card-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
    }}

    .quad-title {{
      font-size: 13.5px;
      font-weight: 800;
      color: var(--text-main);
    }}

    .quad-sub {{
      font-size: 11px;
      color: var(--text-muted);
    }}

    .chart-tooltip {{
      position: fixed;
      pointer-events: none;
      background: rgba(15, 23, 42, 0.96);
      color: #f8fafc;
      padding: 8px 11px;
      border-radius: 7px;
      font-size: 11.5px;
      line-height: 1.4;
      box-shadow: 0 10px 20px rgba(0, 0, 0, 0.22);
      border: 1px solid rgba(148, 163, 184, 0.3);
      z-index: 200;
      max-width: 320px;
    }}

    .svg-interactive {{
      cursor: pointer;
      transition: opacity 0.12s ease;
    }}

    .svg-interactive:hover {{
      opacity: 0.84;
    }}

    footer {{
      text-align: center;
      font-size: 11px;
      color: var(--text-muted);
      padding: 10px 0 4px 0;
      border-top: 1px solid var(--border-light);
    }}

    @media (max-width: 768px) {{
      .grid-2, .charts-quad-grid {{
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

    <!-- NAVEGACIÓN DE LOS 6 APARTADOS -->
    <nav class="tabs-nav">
      <button type="button" onclick="switchTab('tab-graficos')" id="btn-tab-graficos" class="tab-btn active">
        1. Gráficos Interactivos a Pedido
      </button>
      <button type="button" onclick="switchTab('tab-tabla')" id="btn-tab-tabla" class="tab-btn">
        2. Intervenciones Parlamentarias
      </button>
      <button type="button" onclick="switchTab('tab-leyes')" id="btn-tab-leyes" class="tab-btn">
        3. Leyes Tratadas en Recinto
      </button>
      <button type="button" onclick="switchTab('tab-sesiones')" id="btn-tab-sesiones" class="tab-btn">
        4. Sesiones, Fechas y Archivos (1929–1939)
      </button>
      <button type="button" onclick="switchTab('tab-provincias-partidos')" id="btn-tab-provincias-partidos" class="tab-btn">
        5. Provincias, Partidos y Oradores
      </button>
      <button type="button" onclick="switchTab('tab-ner')" id="btn-tab-ner" class="tab-btn">
        6. Palabras Buscadas y Entidades NER
      </button>
    </nav>

    <!-- APARTADO 1: CONSTRUCTOR DE GRÁFICOS A PEDIDO Y PANEL FUNDAMENTAL -->
    <div id="tab-graficos" class="tab-content tab-stack">
      <!-- SECCIÓN A: CONSTRUCTOR A PEDIDO -->
      <section class="card" id="custom-builder-card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Constructor Interactivo de Gráficos a Pedido</h2>
            <p class="section-desc">
              Combiná métrica, eje de agrupación, desglose por serie y tipo de gráfico sobre las intervenciones filtradas. Hacé clic en cualquier barra, punto o celda para sumar ese criterio al filtro activo.
            </p>
          </div>
          <div class="controls-inline">
            <button type="button" onclick="toggleChartTable()" id="btn-toggle-chart-table" class="btn btn-secondary">Ver tabla de datos</button>
            <button type="button" onclick="exportChartDataCSV()" class="btn btn-secondary">Exportar tabla (CSV)</button>
            <button type="button" onclick="downloadChartPNG()" class="btn btn-primary">Descargar gráfico (PNG)</button>
          </div>
        </div>

        <!-- Barra de Atajos (Presets a 1 clic) -->
        <div class="preset-pills" id="chart-presets-bar">
          <button type="button" class="preset-pill active" id="preset-ints_anio" onclick="applyChartPreset('ints_anio')">N° Intervenciones por Año</button>
          <button type="button" class="preset-pill" id="preset-pals_anio" onclick="applyChartPreset('pals_anio')">N° Palabras por Año</button>
          <button type="button" class="preset-pill" id="preset-ints_anio_partido" onclick="applyChartPreset('ints_anio_partido')">Intervenciones por Año y Partido</button>
          <button type="button" class="preset-pill" id="preset-pals_anio_prov" onclick="applyChartPreset('pals_anio_prov')">Palabras por Año y Provincia</button>
          <button type="button" class="preset-pill" id="preset-prov_partido" onclick="applyChartPreset('prov_partido')">Por Provincia y Partido (Ints./Diputado)</button>
          <button type="button" class="preset-pill" id="preset-partido_prov" onclick="applyChartPreset('partido_prov')">Por Partido y Provincia (Ranking)</button>
          <button type="button" class="preset-pill" id="preset-matriz_prov_part" onclick="applyChartPreset('matriz_prov_part')">Matriz Provincia × Partido (Calor)</button>
          <button type="button" class="preset-pill" id="preset-ints_banca" onclick="applyChartPreset('ints_banca')">Palabras / Diputado por Provincia</button>
          <button type="button" class="preset-pill" id="preset-terminos_anio" onclick="applyChartPreset('terminos_anio')">Términos de Política Comercial por Año</button>
        </div>

        <!-- Controles de configuración del gráfico -->
        <div class="chart-builder-toolbar">
          <div class="filter-group">
            <label class="filter-label" for="cb-metric">Métrica (Eje Y / Valor)</label>
            <select id="cb-metric" class="filter-select" onchange="onChartControlChange()">
              <option value="ints">N° de Intervenciones</option>
              <option value="pals">N° de Palabras pronunciadas</option>
              <option value="prom_pals">Promedio de Palabras / Intervención</option>
              <option value="menciones">N° de Menciones de Palabras Buscadas</option>
              <option value="ints_banca">Intervenciones / Diputado de la Provincia</option>
              <option value="pals_banca">Palabras / Diputado de la Provincia</option>
            </select>
          </div>

          <div class="filter-group">
            <label class="filter-label" for="cb-xaxis">Eje Principal (Categorías)</label>
            <select id="cb-xaxis" class="filter-select" onchange="onChartControlChange()">
              <option value="anio">Año (1929–1939)</option>
              <option value="prov">Provincia / Distrito</option>
              <option value="partido">Partido Político / Bloque</option>
              <option value="termino">Palabra / Concepto Buscado</option>
              <option value="camara">Cámara Legislativa</option>
              <option value="ley">Ley Tratada en Recinto</option>
              <option value="parl">Parlamentario / Orador</option>
            </select>
          </div>

          <div class="filter-group">
            <label class="filter-label" for="cb-series">Desglosar por (Series de Color)</label>
            <select id="cb-series" class="filter-select" onchange="onChartControlChange()">
              <option value="none">Sin desglose (Total general)</option>
              <option value="camara">Por Cámara (Diputados vs. Senadores)</option>
              <option value="partido">Por Partido Político</option>
              <option value="prov">Por Provincia / Distrito</option>
              <option value="termino">Por Palabra / Concepto Buscado</option>
              <option value="anio">Por Año (1929–1939)</option>
            </select>
          </div>

          <div class="filter-group">
            <label class="filter-label" for="cb-type">Tipo de Visualización</label>
            <select id="cb-type" class="filter-select" onchange="onChartControlChange()">
              <option value="grouped_bar">Barras Verticales (Agrupadas)</option>
              <option value="stacked_bar">Barras Verticales Apiladas</option>
              <option value="stacked_100">Barras Apiladas 100% (Proporción)</option>
              <option value="line">Líneas de Evolución Temporal</option>
              <option value="horiz_bar">Barras Horizontales (Ranking)</option>
              <option value="heatmap">Matriz Cruzada / Mapa de Calor</option>
            </select>
          </div>

          <div class="filter-group">
            <label class="filter-label" for="cb-topn">Límite de Categorías</label>
            <select id="cb-topn" class="filter-select" onchange="onChartControlChange()">
              <option value="8">Top 8</option>
              <option value="12" selected>Top 12</option>
              <option value="15">Top 15</option>
              <option value="25">Top 25</option>
              <option value="0">Todas</option>
            </select>
          </div>
        </div>

        <!-- Menús desplegables independientes del Constructor -->
        <div id="custom-chart-dropdowns" class="chart-dim-dropdowns" style="margin-bottom: 10px;"></div>

        <div class="chart-builder-actions">
          <div>
            <div style="font-size: 13.5px; font-weight: 800; color: var(--text-main);" id="cb-active-title">N° de Intervenciones por Año (1929–1939)</div>
            <div style="font-size: 11px; color: var(--text-muted);" id="cb-active-subtitle">Cargando datos...</div>
          </div>
          <label class="chart-checkbox-label">
            <input type="checkbox" id="cb-exclude-noid" onchange="onChartControlChange()" />
            <span>Excluir Presidencia / No Identificado</span>
          </label>
        </div>

        <!-- Lienzo Vectorial SVG + Leyenda Interactiva -->
        <div class="chart-stage">
          <div id="custom-chart-svg-wrap"></div>
          <div id="custom-chart-legend" class="legend-wrap hidden"></div>
        </div>

        <!-- Tabla de datos del gráfico (desplegable) -->
        <div id="custom-chart-table-wrap" class="table-wrap table-scroll-y hidden" style="margin-top: 12px;"></div>
      </section>

      <!-- SECCIÓN B: PANEL SIMULTÁNEO DE LOS 4 GRÁFICOS FUNDAMENTALES -->
      <section>
        <div class="section-header" style="margin-bottom: 10px;">
          <div>
            <h2 class="section-title">Vista Rápida: Los 4 Ejes Fundamentales del Debate (1929–1939)</h2>
            <p class="section-desc">
              Actualizados en vivo según los filtros superiores. Podés cambiar el desglose de cada gráfico o ampliarlo en el Constructor superior.
            </p>
          </div>
        </div>

        <div class="charts-quad-grid">
          <!-- Tarjeta 1: N° Intervenciones por Año -->
          <div class="quad-card">
            <div class="quad-card-header">
              <div>
                <div class="quad-title">1. N° de Intervenciones por Año</div>
                <div class="quad-sub" id="q1-sub">Evolución anual (1929–1939)</div>
              </div>
              <div class="controls-inline">
                <select id="q1-sel" class="filter-select" style="width: auto; padding: 4px 8px; font-size: 11px;" onchange="renderFourCoreCharts()">
                  <option value="camara" selected>Por Cámara</option>
                  <option value="partido">Por Partido</option>
                  <option value="prov">Por Provincia</option>
                </select>
                <button type="button" class="btn btn-secondary" style="padding: 4px 8px; font-size: 11px;" onclick="promoteCoreChart(1)">Ampliar</button>
              </div>
            </div>
            <div id="q1-dropdowns" class="chart-dim-dropdowns"></div>
            <div id="q1-svg"></div>
            <div id="q1-legend" class="legend-wrap" style="margin-top: 4px; padding-top: 6px;"></div>
          </div>

          <!-- Tarjeta 2: N° Palabras por Año -->
          <div class="quad-card">
            <div class="quad-card-header">
              <div>
                <div class="quad-title">2. N° de Palabras por Año</div>
                <div class="quad-sub" id="q2-sub">Volumen discursivo anual (1929–1939)</div>
              </div>
              <div class="controls-inline">
                <select id="q2-sel" class="filter-select" style="width: auto; padding: 4px 8px; font-size: 11px;" onchange="renderFourCoreCharts()">
                  <option value="camara" selected>Por Cámara</option>
                  <option value="partido">Por Partido</option>
                  <option value="prov">Por Provincia</option>
                </select>
                <button type="button" class="btn btn-secondary" style="padding: 4px 8px; font-size: 11px;" onclick="promoteCoreChart(2)">Ampliar</button>
              </div>
            </div>
            <div id="q2-dropdowns" class="chart-dim-dropdowns"></div>
            <div id="q2-svg"></div>
            <div id="q2-legend" class="legend-wrap" style="margin-top: 4px; padding-top: 6px;"></div>
          </div>

          <!-- Tarjeta 3: Por Provincia -->
          <div class="quad-card">
            <div class="quad-card-header">
              <div>
                <div class="quad-title">3. Participación por Provincia / Distrito</div>
                <div class="quad-sub" id="q3-sub">Ponderado por cantidad de diputados de cada provincia (15 distritos)</div>
              </div>
              <div class="controls-inline">
                <select id="q3-sel" class="filter-select" style="width: auto; padding: 4px 8px; font-size: 11px;" onchange="renderFourCoreCharts()">
                  <option value="ints_banca" selected>Ints. / Diputado de la Prov. (por Partido)</option>
                  <option value="pals_banca">Palabras / Diputado de la Prov. (por Partido)</option>
                  <option value="ints_partido">N° Intervenciones brutas (por Partido)</option>
                  <option value="pals_partido">N° Palabras brutas (por Partido)</option>
                  <option value="ints_camara">Ints. / Diputado (por Cámara)</option>
                </select>
                <button type="button" class="btn btn-secondary" style="padding: 4px 8px; font-size: 11px;" onclick="promoteCoreChart(3)">Ampliar</button>
              </div>
            </div>
            <div id="q3-dropdowns" class="chart-dim-dropdowns"></div>
            <div id="q3-svg"></div>
            <div id="q3-legend" class="legend-wrap" style="margin-top: 4px; padding-top: 6px;"></div>
          </div>

          <!-- Tarjeta 4: Por Partido Político -->
          <div class="quad-card">
            <div class="quad-card-header">
              <div>
                <div class="quad-title">4. Participación por Partido Político</div>
                <div class="quad-sub" id="q4-sub">Peso de bloques partidarios</div>
              </div>
              <div class="controls-inline">
                <select id="q4-sel" class="filter-select" style="width: auto; padding: 4px 8px; font-size: 11px;" onchange="renderFourCoreCharts()">
                  <option value="ints_prov" selected>N° Intervenciones (por Provincia)</option>
                  <option value="pals_prov">N° Palabras (por Provincia)</option>
                  <option value="ints_camara">N° Intervenciones (por Cámara)</option>
                  <option value="ints_anio">Evolución por Año</option>
                </select>
                <button type="button" class="btn btn-secondary" style="padding: 4px 8px; font-size: 11px;" onclick="promoteCoreChart(4)">Ampliar</button>
              </div>
            </div>
            <div id="q4-dropdowns" class="chart-dim-dropdowns"></div>
            <div id="q4-svg"></div>
            <div id="q4-legend" class="legend-wrap" style="margin-top: 4px; padding-top: 6px;"></div>
          </div>
        </div>
      </section>
    </div>

    <!-- APARTADO 2: TABLA DOCUMENTAL DE INTERVENCIONES -->
    <div id="tab-tabla" class="tab-content card hidden">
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
          <div id="m-obs-wrap" class="hidden" style="background: #fefce8; border: 1px solid #fde047; border-radius: var(--radius-md); padding: 9px 12px;">
            <div class="meta-item-label" style="color: #854d0e;">Observaciones Históricas (Padrón Excel)</div>
            <div id="m-obs-text" style="font-size: 12px; color: #713f12; margin-top: 2px;"></div>
          </div>
          <div>
            <div class="meta-item-label" style="margin-bottom: 5px;">Ley(es) Tratada(s) durante la Intervención</div>
            <div id="m-leyes-box" style="display: flex; flex-wrap: wrap; gap: 6px;"></div>
          </div>
          <div>
            <div class="meta-item-label" style="margin-bottom: 5px;">Conceptos y Entidades NER Detectadas</div>
            <div id="m-ner-box" style="display: flex; flex-wrap: wrap; gap: 6px;"></div>
          </div>
          <div>
            <div style="display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px;">
              <div class="meta-item-label">Texto Completo de la Intervención <span id="m-texto-info" style="font-weight: 500; text-transform: none; color: var(--text-secondary);"></span></div>
              <button type="button" onclick="scrollToFirstHighlight()" class="btn btn-secondary" style="padding: 3px 9px; font-size: 11px;">Ir a la primera coincidencia resaltada</button>
            </div>
            <div class="speech-full-box" id="m-texto"></div>
          </div>
        </div>
      </div>
    </div>

    <!-- TOOLTIP FLOTANTE PARA GRÁFICOS -->
    <div id="chart-tooltip" class="chart-tooltip hidden"></div>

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
          let baseTk = tk;
          let suffix = '';
          const prep = new Set(['para', 'como', 'ante', 'bajo', 'hacia', 'hasta', 'sobre', 'entre', 'desde', 'segun', 'contra']);
          if (tk.length >= 4 && /^[a-z]+$/.test(tk) && !prep.has(tk)) {{
            if (!tk.endsWith('s')) {{
              suffix = '(?:s|es)?';
            }} else if (!tk.endsWith('is') && !tk.endsWith('us') && !tk.endsWith('ss')) {{
              if (tk.endsWith('es') && tk.length > 4 && 'lnrdjz'.includes(tk[tk.length - 3])) {{
                baseTk = tk.slice(0, -2);
                suffix = '(?:es)?';
              }} else if (tk.length > 4) {{
                baseTk = tk.slice(0, -1);
                suffix = 's?';
              }}
            }}
          }}
          let out = '';
          for (const ch of baseTk) {{
            if (ch === 'a') out += '[aáàä]';
            else if (ch === 'e') out += '[eéèë]';
            else if (ch === 'i') out += '[iíìï]';
            else if (ch === 'o') out += '[oóòö]';
            else if (ch === 'u') out += '[uúùü]';
            else if (ch === 'n') out += '[nñ]';
            else if (/\\d/.test(ch)) out += ch + '\\\\.?';
            else out += ch.replace(/[.*+?^${{}}()|[\\]\\\\]/g, '\\\\$&');
          }}
          return out + suffix;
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

    let openChartDropdownKey = null;

    function closeAllDropdowns() {{
      document.querySelectorAll('.ms-panel, .cf-dd-panel').forEach(p => p.classList.add('hidden'));
      openDropdownKey = null;
      openChartDropdownKey = null;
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
      renderChartsTab();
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

    // Modal de Ficha Documental (Texto Completo)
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
          <div class="meta-item-label">Coalición / Bloque</div>
          <div class="meta-item-val">${{escapeHtml(r.coalicion || 'Sin Especificar')}}</div>
        </div>
        <div>
          <div class="meta-item-label">Extensión del Discurso</div>
          <div class="meta-item-val mono">${{r.pals.toLocaleString('es-AR')}} palabras</div>
        </div>
      `;

      const obsWrap = document.getElementById('m-obs-wrap');
      const obsTxt = document.getElementById('m-obs-text');
      if (obsWrap && obsTxt) {{
        if (r.obs && String(r.obs).trim()) {{
          obsTxt.textContent = r.obs;
          obsWrap.classList.remove('hidden');
        }} else {{
          obsTxt.textContent = '';
          obsWrap.classList.add('hidden');
        }}
      }}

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

      const fullText = (
        DASHBOARD_DATA.textos_completos &&
        (DASHBOARD_DATA.textos_completos[String(r.id)] ?? DASHBOARD_DATA.textos_completos[r.id])
      ) || r.texto_completo || r.texto || '';
      const infoEl = document.getElementById('m-texto-info');
      if (infoEl) {{
        infoEl.textContent = `(${{r.pals.toLocaleString('es-AR')}} palabras · ${{fullText.length.toLocaleString('es-AR')}} caracteres)`;
      }}
      const txtEl = document.getElementById('m-texto');
      txtEl.innerHTML = highlightText(fullText, r.terminos || []);
      txtEl.scrollTop = 0;
      document.getElementById('modal-detalle').classList.remove('hidden');
    }}

    function scrollToFirstHighlight() {{
      const box = document.getElementById('m-texto');
      if (!box) return;
      const firstMark = box.querySelector('.hl-term');
      if (firstMark) {{
        firstMark.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
      }}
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

    // =========================================================================
    // PESTAÑA 1: CONSTRUCTOR DE GRÁFICOS A PEDIDO Y PANEL DE 4 EJES FUNDAMENTALES
    // =========================================================================
    const CHART_PALETTE = [
      '#1e3a8a', '#b91c1c', '#059669', '#d97706', '#6d28d9', '#0284c7',
      '#db2777', '#0f766e', '#ea580c', '#4f46e5', '#65a30d', '#334155',
      '#9333ea', '#0891b2', '#be123c', '#15803d', '#b45309', '#475569'
    ];
    const NAMED_COLORS = {{
      'Total': '#1e3a8a',
      'Diputados': '#1d4ed8',
      'Senadores': '#059669',
      'Partido Demócrata Nacional': '#1e3a8a',
      'Partido Socialista': '#dc2626',
      'Unión Cívica Radical': '#0284c7',
      'Partido Demócrata Progresista': '#7c3aed',
      'Unión Cívica Radical Antipersonalista': '#0d9488',
      'Partido Conservador': '#4338ca',
      'Partido Socialista Independiente': '#db2777',
      'Partido Liberal': '#d97706',
      'Partido Popular de Jujuy': '#65a30d',
      'Unión Cívica Radical de Santa Fe': '#0891b2',
      'Unión Cívica Radical Unificada': '#0f766e',
      'Concordancia': '#312e81',
      'Defensa Provincial Bandera Blanca': '#ea580c',
      'Unión Cívica Radical Junta Reorganizadora Nacional': '#be123c',
      'Concentración Cívica': '#9333ea',
      'Unión Cívica Radical Concurrencista': '#0369a1',
      'Unión Cívica Radical Bloquista': '#15803d',
      'Pacto Autonomista Liberal': '#b45309',
      'Poder Ejecutivo Nacional': '#475569',
      'Autoridad de Cámara / Secretaría': '#64748b',
      'Sin Especificar': '#cbd5e1',
      'Otros': '#94a3b8'
    }};

    const CHART_PRESETS = {{
      ints_anio: {{
        metric: 'ints', xAxis: 'anio', seriesBy: 'camara', chartType: 'stacked_bar', topN: '0', excludeNoId: false,
        title: 'N° de Intervenciones por Año (1929–1939)'
      }},
      pals_anio: {{
        metric: 'pals', xAxis: 'anio', seriesBy: 'camara', chartType: 'stacked_bar', topN: '0', excludeNoId: false,
        title: 'N° de Palabras Pronunciadas por Año (1929–1939)'
      }},
      ints_anio_partido: {{
        metric: 'ints', xAxis: 'anio', seriesBy: 'partido', chartType: 'stacked_bar', topN: '0', excludeNoId: true,
        title: 'N° de Intervenciones por Año y Partido Político'
      }},
      pals_anio_prov: {{
        metric: 'pals', xAxis: 'anio', seriesBy: 'prov', chartType: 'stacked_bar', topN: '0', excludeNoId: true,
        title: 'N° de Palabras por Año y Provincia'
      }},
      prov_partido: {{
        metric: 'ints_banca', xAxis: 'prov', seriesBy: 'partido', chartType: 'horiz_bar', topN: '0', excludeNoId: true,
        title: 'Intervenciones por Diputado de cada Provincia desglosadas por Partido Político'
      }},
      partido_prov: {{
        metric: 'ints', xAxis: 'partido', seriesBy: 'prov', chartType: 'horiz_bar', topN: '0', excludeNoId: true,
        title: 'Intervenciones por Partido Político desglosadas por Provincia'
      }},
      matriz_prov_part: {{
        metric: 'ints', xAxis: 'prov', seriesBy: 'partido', chartType: 'heatmap', topN: '0', excludeNoId: true,
        title: 'Matriz Cruzada: Provincia × Partido Político (N° Intervenciones)'
      }},
      ints_banca: {{
        metric: 'pals_banca', xAxis: 'prov', seriesBy: 'partido', chartType: 'horiz_bar', topN: '0', excludeNoId: true,
        title: 'Palabras por Diputado de cada Provincia desglosadas por Partido Político'
      }},
      terminos_anio: {{
        metric: 'menciones', xAxis: 'anio', seriesBy: 'termino', chartType: 'line', topN: '0', excludeNoId: false,
        title: 'Evolución Anual de Términos de Política Comercial (Menciones)'
      }}
    }};

    const METRIC_LABELS = {{
      ints: 'N° de Intervenciones',
      pals: 'N° de Palabras',
      prom_pals: 'Promedio de Palabras / Intervención',
      menciones: 'N° de Menciones',
      ints_banca: 'Intervenciones / Diputado de la Provincia',
      pals_banca: 'Palabras / Diputado de la Provincia'
    }};

    const AXIS_LABELS = {{
      anio: 'Año',
      prov: 'Provincia / Distrito',
      partido: 'Partido Político',
      termino: 'Término Buscado',
      camara: 'Cámara Legislativa',
      ley: 'Ley Tratada',
      parl: 'Parlamentario',
      none: 'Sin desglose'
    }};

    let hiddenCustomSeries = new Set();
    let lastChartAxisSignature = 'anio|camara';
    let lastXAxisVal = 'anio';
    let LAST_CUSTOM_CHART_DATA = null;
    let TOOLTIP_META = {{}};
    let tooltipSeq = 0;

    // Estado de menús desplegables independientes por gráfico (custom, q1, q2, q3, q4)
    const CHART_IDS = ['custom', 'q1', 'q2', 'q3', 'q4'];
    const CHART_DIMS = ['partido', 'prov', 'anio', 'camara', 'termino', 'ley', 'parl'];
    const CF_DIM_META = {{
      partido: {{ label: 'Partidos', allLabel: 'Todos', canGroupOtros: true, defaultGroupOtros: true, hasSwatch: true }},
      prov: {{ label: 'Provincias', allLabel: 'Todas', canGroupOtros: true, defaultGroupOtros: false, hasSwatch: false }},
      anio: {{ label: 'Años', allLabel: 'Todos', canGroupOtros: false, defaultGroupOtros: false, hasSwatch: false }},
      camara: {{ label: 'Cámaras', allLabel: 'Ambas', canGroupOtros: false, defaultGroupOtros: false, hasSwatch: true }},
      termino: {{ label: 'Términos', allLabel: 'Todos', canGroupOtros: true, defaultGroupOtros: false, hasSwatch: false }},
      ley: {{ label: 'Leyes', allLabel: 'Todas', canGroupOtros: true, defaultGroupOtros: false, hasSwatch: false }},
      parl: {{ label: 'Oradores', allLabel: 'Todos', canGroupOtros: true, defaultGroupOtros: false, hasSwatch: false }}
    }};

    const ALL_DIM_VALUES = {{
      partido: [], prov: [], anio: [], camara: [], termino: [], ley: [], parl: []
    }};
    const CHART_FILTERS = {{}};

    function getRowRawDimKeys(r, dim) {{
      if (dim === 'anio') return [String(r.anio)];
      if (dim === 'prov') return [r.prov || 'No Identificada'];
      if (dim === 'partido') return [r.partido || 'Sin Especificar'];
      if (dim === 'camara') return [r.camara || 'Sin Cámara'];
      if (dim === 'parl') return [r.parl || 'No Identificado'];
      if (dim === 'ley') return (Array.isArray(r.leyes) && r.leyes.length ? r.leyes : [r.ley || 'Sin ley']);
      if (dim === 'termino') return (Array.isArray(r.terminos) && r.terminos.length ? r.terminos : []);
      return ['Total'];
    }}

    (function initAllChartDimValues() {{
      const dimCnt = {{
        partido: {{}}, prov: {{}}, anio: {{}}, camara: {{}}, termino: {{}}, ley: {{}}, parl: {{}}
      }};
      for (const r of ALL_ROWS) {{
        for (const dim of CHART_DIMS) {{
          for (const v of getRowRawDimKeys(r, dim)) {{
            dimCnt[dim][v] = (dimCnt[dim][v] || 0) + 1;
          }}
        }}
      }}
      for (const dim of CHART_DIMS) {{
        const entries = Object.entries(dimCnt[dim]);
        if (dim === 'anio') {{
          entries.sort((a, b) => Number(a[0]) - Number(b[0]));
        }} else {{
          entries.sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
        }}
        ALL_DIM_VALUES[dim] = entries.map(e => String(e[0]));
      }}
      for (const cid of CHART_IDS) {{
        CHART_FILTERS[cid] = {{}};
        for (const dim of CHART_DIMS) {{
          CHART_FILTERS[cid][dim] = {{
            selected: new Set(ALL_DIM_VALUES[dim]),
            groupOtros: Boolean(CF_DIM_META[dim].defaultGroupOtros),
            search: ''
          }};
        }}
      }}
    }})();

    function getChartDimState(chartId, dim) {{
      const cid = CHART_FILTERS[chartId] ? chartId : 'custom';
      return CHART_FILTERS[cid][dim];
    }}

    function getSeriesColor(name, idx) {{
      if (NAMED_COLORS[name]) return NAMED_COLORS[name];
      return CHART_PALETTE[idx % CHART_PALETTE.length];
    }}

    function isNoIdActor(r) {{
      const pt = String(r.partido || '');
      const pr = String(r.prov || '');
      const pa = String(r.parl || '');
      return (
        pt === 'No Identificado' ||
        pt === 'Autoridad de Cámara / Secretaría' ||
        pt === 'Poder Ejecutivo Nacional' ||
        pr === 'No Identificada' ||
        pr === 'Institucional (Recinto)' ||
        pr === 'Gabinete Nacional' ||
        pa.startsWith('Presidencia /') ||
        pa.startsWith('Poder Ejecutivo /')
      );
    }}

    function getChartActiveDims(chartId, xAxis, seriesBy) {{
      const dims = [];
      const addDim = d => {{
        if (d && d !== 'none' && CF_DIM_META[d] && !dims.includes(d)) dims.push(d);
      }};
      addDim(xAxis);
      addDim(seriesBy);
      addDim('partido');
      addDim('prov');
      if (chartId === 'custom') {{
        addDim('anio');
        addDim('camara');
      }} else if (chartId === 'q3' || chartId === 'q4') {{
        addDim('anio');
      }}
      return dims;
    }}

    function computeChartDimCounts(chartId, dim, xAxis, seriesBy, excludeNoId) {{
      const isPerBancaProv = (xAxis === 'prov');
      const counts = {{}};
      for (const r of filteredRows) {{
        if (excludeNoId && isNoIdActor(r)) continue;
        if (isPerBancaProv && excludeNoId && !BANCAS_DIP[r.prov]) continue;
        for (const v of getRowRawDimKeys(r, dim)) {{
          const sv = String(v);
          counts[sv] = (counts[sv] || 0) + 1;
        }}
      }}
      const entries = Object.entries(counts);
      if (dim === 'anio') {{
        entries.sort((a, b) => Number(a[0]) - Number(b[0]));
      }} else {{
        entries.sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
      }}
      return entries;
    }}

    function formatChartDdBtnLabel(chartId, dim, availEntries, onAxisOrSeries) {{
      const st = getChartDimState(chartId, dim);
      const meta = CF_DIM_META[dim];
      const availKeys = availEntries.map(e => String(e[0]));
      const totalAvail = availKeys.length;
      const checkedAvail = availKeys.filter(k => st.selected.has(k)).length;

      if (checkedAvail === totalAvail && totalAvail > 0) {{
        return {{
          text: `${{meta.label}}: ${{meta.allLabel}} (${{totalAvail}})`,
          filtered: false
        }};
      }}
      const suffixOtros = (onAxisOrSeries && meta.canGroupOtros && st.groupOtros && checkedAvail < totalAvail)
        ? ' + Otros'
        : '';
      return {{
        text: `${{meta.label}}: ${{checkedAvail}}/${{totalAvail}}${{suffixOtros}}`,
        filtered: true
      }};
    }}

    function renderChartDropdownBar(containerId, chartId, cfg) {{
      const wrap = document.getElementById(containerId);
      if (!wrap) return;
      const xAxis = cfg.xAxis || 'anio';
      const seriesBy = (cfg.seriesBy && cfg.seriesBy !== xAxis) ? cfg.seriesBy : 'none';
      const excludeNoId = Boolean(cfg.excludeNoId);
      const dims = getChartActiveDims(chartId, xAxis, seriesBy);
      const prevOpen = openChartDropdownKey;

      wrap.innerHTML = '';
      dims.forEach((dim, dIdx) => {{
        const ddKey = chartId + '|' + dim;
        const st = getChartDimState(chartId, dim);
        const meta = CF_DIM_META[dim];
        const onAxisOrSeries = (dim === xAxis || dim === seriesBy);
        const availEntries = computeChartDimCounts(chartId, dim, xAxis, seriesBy, excludeNoId);
        const lblInfo = formatChartDdBtnLabel(chartId, dim, availEntries, onAxisOrSeries);
        const isOpen = (prevOpen === ddKey);
        const alignRight = (chartId === 'q2' || chartId === 'q4') && dIdx >= Math.max(1, dims.length - 2);

        const ddWrap = document.createElement('div');
        ddWrap.className = 'cf-dd-wrap';
        ddWrap.id = `cf-wrap-${{chartId}}-${{dim}}`;
        ddWrap.onclick = e => e.stopPropagation();

        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'cf-dd-btn' + (lblInfo.filtered ? ' is-filtered' : '');
        btn.id = `cf-btn-${{chartId}}-${{dim}}`;
        btn.innerHTML = `<span id="cf-lbl-${{chartId}}-${{dim}}">${{escapeHtml(lblInfo.text)}}</span><span class="ms-caret">▾</span>`;
        btn.onclick = e => toggleChartDropdown(chartId, dim, e);

        const panel = document.createElement('div');
        panel.className = 'cf-dd-panel' + (alignRight ? ' align-right' : '') + (isOpen ? '' : ' hidden');
        panel.id = `cf-panel-${{chartId}}-${{dim}}`;
        panel.onclick = e => e.stopPropagation();

        const topBar = document.createElement('div');
        topBar.className = 'ms-top-bar';
        if (availEntries.length > 5) {{
          const sInp = document.createElement('input');
          sInp.type = 'text';
          sInp.className = 'ms-search';
          sInp.id = `cf-search-${{chartId}}-${{dim}}`;
          sInp.placeholder = `Buscar ${{meta.label.toLowerCase()}}...`;
          sInp.value = st.search || '';
          sInp.oninput = () => {{
            st.search = sInp.value || '';
            renderChartDimOptions(chartId, dim, xAxis, seriesBy, excludeNoId);
          }};
          topBar.appendChild(sInp);
        }}

        const actRow = document.createElement('div');
        actRow.className = 'ms-actions';
        const btnAll = document.createElement('button');
        btnAll.type = 'button';
        btnAll.className = 'ms-action-link';
        btnAll.textContent = 'Marcar todos';
        btnAll.onclick = () => selectAllChartDim(chartId, dim, true, xAxis, seriesBy, excludeNoId);

        const btnNone = document.createElement('button');
        btnNone.type = 'button';
        btnNone.className = 'ms-action-link';
        btnNone.textContent = 'Desmarcar todos';
        btnNone.onclick = () => selectAllChartDim(chartId, dim, false, xAxis, seriesBy, excludeNoId);

        actRow.appendChild(btnAll);
        actRow.appendChild(btnNone);
        topBar.appendChild(actRow);
        panel.appendChild(topBar);

        if (meta.canGroupOtros && onAxisOrSeries) {{
          const otrosLbl = document.createElement('label');
          otrosLbl.className = 'cf-dd-otros-bar';
          const otrosCb = document.createElement('input');
          otrosCb.type = 'checkbox';
          otrosCb.id = `cf-otros-${{chartId}}-${{dim}}`;
          otrosCb.checked = Boolean(st.groupOtros);
          otrosCb.onchange = () => {{
            st.groupOtros = Boolean(otrosCb.checked);
            refreshChartAfterDropdownChange(chartId, dim, xAxis, seriesBy, excludeNoId);
          }};
          const otrosSpan = document.createElement('span');
          otrosSpan.textContent = 'Agrupar desmarcados en «Otros»';
          otrosLbl.appendChild(otrosCb);
          otrosLbl.appendChild(otrosSpan);
          panel.appendChild(otrosLbl);
        }}

        const optsDiv = document.createElement('div');
        optsDiv.className = 'ms-options';
        optsDiv.id = `cf-opts-${{chartId}}-${{dim}}`;
        panel.appendChild(optsDiv);

        ddWrap.appendChild(btn);
        ddWrap.appendChild(panel);
        wrap.appendChild(ddWrap);

        renderChartDimOptions(chartId, dim, xAxis, seriesBy, excludeNoId);
      }});
    }}

    function renderChartDimOptions(chartId, dim, xAxis, seriesBy, excludeNoId) {{
      const optsEl = document.getElementById(`cf-opts-${{chartId}}-${{dim}}`);
      if (!optsEl) return;
      const st = getChartDimState(chartId, dim);
      const meta = CF_DIM_META[dim];
      const onAxisOrSeries = (dim === xAxis || dim === seriesBy);
      const allAvail = computeChartDimCounts(chartId, dim, xAxis, seriesBy, excludeNoId);
      const q = normalizeTextJS(st.search || '');
      const shown = q ? allAvail.filter(([k]) => normalizeTextJS(k).includes(q)) : allAvail;

      const btnEl = document.getElementById(`cf-btn-${{chartId}}-${{dim}}`);
      const lblEl = document.getElementById(`cf-lbl-${{chartId}}-${{dim}}`);
      if (btnEl && lblEl) {{
        const lblInfo = formatChartDdBtnLabel(chartId, dim, allAvail, onAxisOrSeries);
        lblEl.textContent = lblInfo.text;
        btnEl.classList.toggle('is-filtered', lblInfo.filtered);
      }}

      optsEl.innerHTML = '';
      if (shown.length === 0) {{
        optsEl.innerHTML = '<div style="padding:10px;font-size:11px;color:var(--text-muted);text-align:center;">Sin coincidencias</div>';
        return;
      }}

      shown.forEach(([k, cnt], idx) => {{
        const sk = String(k);
        const isChecked = st.selected.has(sk);
        const row = document.createElement('label');
        row.className = 'ms-opt' + (isChecked ? ' checked' : '');
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = isChecked;
        cb.onchange = () => {{
          if (cb.checked) st.selected.add(sk);
          else st.selected.delete(sk);
          refreshChartAfterDropdownChange(chartId, dim, xAxis, seriesBy, excludeNoId);
        }};
        row.appendChild(cb);

        if (meta.hasSwatch) {{
          const sw = document.createElement('span');
          sw.className = 'cf-swatch-dot';
          sw.style.background = isChecked ? getSeriesColor(sk, idx) : '#94a3b8';
          row.appendChild(sw);
        }}

        const lbl = document.createElement('span');
        lbl.className = 'ms-opt-label';
        lbl.title = sk;
        lbl.textContent = sk;
        row.appendChild(lbl);

        const badge = document.createElement('span');
        badge.className = 'ms-opt-cnt mono';
        const suffix = (!isChecked && onAxisOrSeries && meta.canGroupOtros && st.groupOtros) ? ' → Otros' : '';
        badge.textContent = cnt.toLocaleString('es-AR') + suffix;
        row.appendChild(badge);

        optsEl.appendChild(row);
      }});
    }}

    function toggleChartDropdown(chartId, dim, evt) {{
      if (evt) evt.stopPropagation();
      const ddKey = chartId + '|' + dim;
      const targetPanel = document.getElementById(`cf-panel-${{chartId}}-${{dim}}`);
      if (!targetPanel) return;
      const isOpen = !targetPanel.classList.contains('hidden');
      closeAllDropdowns();
      if (!isOpen) {{
        targetPanel.classList.remove('hidden');
        openChartDropdownKey = ddKey;
        const sInp = document.getElementById(`cf-search-${{chartId}}-${{dim}}`);
        if (sInp) sInp.focus();
      }}
    }}

    function selectAllChartDim(chartId, dim, checked, xAxis, seriesBy, excludeNoId) {{
      const st = getChartDimState(chartId, dim);
      const q = normalizeTextJS(st.search || '');
      const avail = computeChartDimCounts(chartId, dim, xAxis, seriesBy, excludeNoId);
      for (const [k] of avail) {{
        const sk = String(k);
        if (q && !normalizeTextJS(sk).includes(q)) continue;
        if (checked) st.selected.add(sk);
        else st.selected.delete(sk);
      }}
      refreshChartAfterDropdownChange(chartId, dim, xAxis, seriesBy, excludeNoId);
    }}

    function refreshChartAfterDropdownChange(chartId, dim, xAxis, seriesBy, excludeNoId) {{
      renderChartDimOptions(chartId, dim, xAxis, seriesBy, excludeNoId);
      renderSingleChartById(chartId);
    }}

    function formatMetricVal(val, metric, compactAxis = false) {{
      if (!isFinite(val)) return '0';
      if (metric === 'prom_pals' || metric === 'ints_banca' || metric === 'pals_banca') {{
        if (compactAxis && val >= 10000) return (val / 1000).toFixed(1).replace('.', ',') + 'k';
        if (val === 0) return '0';
        if (val >= 100) return Math.round(val).toLocaleString('es-AR');
        return val.toLocaleString('es-AR', {{ minimumFractionDigits: 1, maximumFractionDigits: 2 }});
      }}
      if (compactAxis) {{
        if (val >= 1000000) return (val / 1000000).toFixed(1).replace('.', ',') + 'M';
        if (val >= 10000) return (val / 1000).toFixed(0) + 'k';
        if (val >= 1000) return (val / 1000).toFixed(1).replace('.', ',') + 'k';
      }}
      return Math.round(val).toLocaleString('es-AR');
    }}

    function getDimKeysForChart(r, dim, chartId) {{
      const st = getChartDimState(chartId, dim);
      const meta = CF_DIM_META[dim];
      const rawKeys = getRowRawDimKeys(r, dim);
      if (!rawKeys.length) return [];
      const kept = [];
      let hasUnchecked = false;
      for (const rk of rawKeys) {{
        const sv = String(rk);
        if (st.selected.has(sv)) {{
          kept.push(sv);
        }} else {{
          hasUnchecked = true;
        }}
      }}
      if (hasUnchecked && meta && meta.canGroupOtros && st.groupOtros) {{
        if (!kept.includes('Otros') && (rawKeys.length === 1 || kept.length === 0)) {{
          kept.push('Otros');
        }}
      }}
      return kept;
    }}

    function rowPassesChartSecondaryFilters(r, chartId, xAxis, seriesBy) {{
      for (const dim of CHART_DIMS) {{
        if (dim === xAxis || dim === seriesBy) continue;
        const st = getChartDimState(chartId, dim);
        const univ = ALL_DIM_VALUES[dim] || [];
        if (st.selected.size >= univ.length) continue;
        const rawKeys = getRowRawDimKeys(r, dim);
        if (!rawKeys.some(k => st.selected.has(String(k)))) return false;
      }}
      return true;
    }}

    function aggregateChartData(rows, cfg) {{
      const chartId = cfg.chartId || 'custom';
      const metric = cfg.metric || 'ints';
      const xAxis = cfg.xAxis || 'anio';
      let seriesBy = cfg.seriesBy || 'none';
      if (seriesBy === xAxis) seriesBy = 'none';
      const topN = parseInt(cfg.topN || '0', 10);
      const excludeNoId = Boolean(cfg.excludeNoId);
      const isPerBanca = (metric === 'ints_banca' || metric === 'pals_banca');

      let workRows = rows;
      if (excludeNoId) {{
        workRows = workRows.filter(r => !isNoIdActor(r));
      }}

      let perBancaNote = '';
      if (isPerBanca) {{
        workRows = workRows.filter(r => Boolean(BANCAS_DIP[r.prov]));
        perBancaNote = 'Per-capitalizado por cantidad de diputados nacionales de cada provincia (158 bancas)';
      }} else if (xAxis === 'prov' && excludeNoId) {{
        workRows = workRows.filter(r => Boolean(BANCAS_DIP[r.prov]));
      }}

      workRows = workRows.filter(r => rowPassesChartSecondaryFilters(r, chartId, xAxis, seriesBy));

      // Estructura: acc[xKey][sKey] = {{ ints, pals, menc, wInts, wPals, otrosDetalle }}
      const acc = {{}};
      const xTotals = {{}};
      const sTotals = {{}};

      const ensureCell = (xk, sk) => {{
        if (!acc[xk]) acc[xk] = {{}};
        if (!acc[xk][sk]) acc[xk][sk] = {{ ints: 0, pals: 0, menc: 0, wInts: 0, wPals: 0, otrosDetalle: {{}} }};
        return acc[xk][sk];
      }};

      const getBancasDivisor = (r) => {{
        return BANCAS_DIP[r.prov] || 1;
      }};

      const getCellVal = (cell) => {{
        if (!cell) return 0;
        if (metric === 'ints') return cell.ints;
        if (metric === 'pals') return cell.pals;
        if (metric === 'menciones') return cell.menc;
        if (metric === 'prom_pals') return cell.ints > 0 ? (cell.pals / cell.ints) : 0;
        if (metric === 'ints_banca') return cell.wInts;
        if (metric === 'pals_banca') return cell.wPals;
        return cell.ints;
      }};

      for (const r of workRows) {{
        const xKeys = getDimKeysForChart(r, xAxis, chartId);
        if (!xKeys.length) continue;
        const sKeys = seriesBy === 'none' ? ['Total'] : getDimKeysForChart(r, seriesBy, chartId);
        if (!sKeys.length) continue;

        const palsRow = r.pals || 0;
        const divBanca = isPerBanca ? getBancasDivisor(r) : 1;
        const rawParty = r.partido || 'Sin Especificar';

        for (const xk of xKeys) {{
          for (const sk of sKeys) {{
            const cell = ensureCell(xk, sk);
            cell.ints += 1;
            cell.pals += palsRow;
            let mVal = 0;
            if (xAxis === 'termino') mVal = (r.menciones && r.menciones[xk]) ? r.menciones[xk] : 1;
            else if (seriesBy === 'termino') mVal = (r.menciones && r.menciones[sk]) ? r.menciones[sk] : 1;
            else if (r.menciones) {{
              for (const mv of Object.values(r.menciones)) mVal += mv;
            }}
            cell.menc += mVal;
            cell.wInts += 1 / divBanca;
            cell.wPals += palsRow / divBanca;
            if (xk === 'Otros' || sk === 'Otros') {{
              cell.otrosDetalle[rawParty] = (cell.otrosDetalle[rawParty] || 0) + 1;
            }}
          }}
        }}
      }}

      // Calcular totales para ordenar categorías X y series S
      for (const [xk, sObj] of Object.entries(acc)) {{
        let xAgg = {{ ints: 0, pals: 0, menc: 0, wInts: 0, wPals: 0 }};
        for (const [sk, cell] of Object.entries(sObj)) {{
          const v = getCellVal(cell);
          sTotals[sk] = (sTotals[sk] || 0) + v;
          xAgg.ints += cell.ints;
          xAgg.pals += cell.pals;
          xAgg.menc += cell.menc;
          xAgg.wInts += cell.wInts;
          xAgg.wPals += cell.wPals;
        }}
        xTotals[xk] = getCellVal(xAgg);
      }}

      // Orden de categorías X (colocando 'Otros' siempre al final)
      let categories = Object.keys(acc);
      if (xAxis === 'anio') {{
        const stAnio = getChartDimState(chartId, 'anio');
        if (SELECTED.anio.size === 0 && !dateFrom && !dateTo) {{
          const fullYears = [];
          for (let y = 1929; y <= 1939; y++) {{
            if (stAnio.selected.has(String(y))) fullYears.push(String(y));
          }}
          categories = fullYears;
        }} else {{
          categories.sort((a, b) => Number(a) - Number(b));
        }}
      }} else {{
        categories.sort((a, b) => {{
          if (a === 'Otros' && b !== 'Otros') return 1;
          if (b === 'Otros' && a !== 'Otros') return -1;
          return (xTotals[b] || 0) - (xTotals[a] || 0) || a.localeCompare(b);
        }});
        if (topN > 0 && xAxis !== 'partido' && categories.length > topN) {{
          categories = categories.slice(0, topN);
        }}
      }}

      // Orden de series sin recortar ni ocultar partidos o provincias elegidas por el usuario
      let seriesList = [];
      if (seriesBy === 'none') {{
        seriesList = ['Total'];
      }} else if (seriesBy === 'anio') {{
        seriesList = Object.keys(sTotals).sort((a, b) => Number(a) - Number(b));
      }} else {{
        const sortedS = Object.keys(sTotals).sort((a, b) => {{
          if (a === 'Otros' && b !== 'Otros') return 1;
          if (b === 'Otros' && a !== 'Otros') return -1;
          return (sTotals[b] || 0) - (sTotals[a] || 0) || a.localeCompare(b);
        }});
        const maxSeries = cfg.maxSeries || 7;
        const shouldAutoCap = (seriesBy === 'termino' || seriesBy === 'ley') && sortedS.length > maxSeries;
        if (shouldAutoCap) {{
          seriesList = sortedS.slice(0, maxSeries);
          const overflowSet = new Set(sortedS.slice(maxSeries));
          for (const xk of categories) {{
            if (!acc[xk]) continue;
            for (const ov of overflowSet) {{
              if (!acc[xk][ov]) continue;
              const oCell = acc[xk][ov];
              const target = ensureCell(xk, 'Otros');
              target.ints += oCell.ints;
              target.pals += oCell.pals;
              target.menc += oCell.menc;
              target.wInts += oCell.wInts;
              target.wPals += oCell.wPals;
              delete acc[xk][ov];
            }}
          }}
          if (Object.values(acc).some(sObj => sObj['Otros'])) {{
            seriesList.push('Otros');
          }}
        }} else {{
          seriesList = sortedS;
        }}
      }}

      // Caso especial: promedio anual cuando xAxis === 'anio' y ints_banca / pals_banca sin desglose por provincia
      const values = {{}};
      const cellsDetail = {{}};
      for (const xk of categories) {{
        values[xk] = {{}};
        cellsDetail[xk] = {{}};
        for (const sk of seriesList) {{
          const cell = (acc[xk] && acc[xk][sk]) ? acc[xk][sk] : {{ ints: 0, pals: 0, menc: 0, wInts: 0, wPals: 0 }};
          values[xk][sk] = getCellVal(cell);
          cellsDetail[xk][sk] = cell;
        }}
      }}

      return {{
        categories,
        seriesList,
        values,
        cellsDetail,
        metric,
        xAxis,
        seriesBy,
        totalRowsAnalyzed: workRows.length,
        perBancaNote
      }};
    }}

    function niceTicks(maxVal, count = 5) {{
      if (maxVal <= 0) return [0, 1, 2, 3, 4];
      const roughStep = maxVal / count;
      const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
      const norm = roughStep / mag;
      let stepMult = 1;
      if (norm > 5) stepMult = 10;
      else if (norm > 2.5) stepMult = 5;
      else if (norm > 1.2) stepMult = 2;
      const step = stepMult * mag;
      const top = Math.ceil(maxVal / step) * step;
      const ticks = [];
      for (let v = 0; v <= top + step * 0.001; v += step) {{
        ticks.push(v);
      }}
      return ticks;
    }}

    function registerTooltipMeta(meta) {{
      tooltipSeq++;
      const tid = 'tip_' + tooltipSeq;
      TOOLTIP_META[tid] = meta;
      return tid;
    }}

    function interpolateHeatColor(ratio) {{
      if (ratio <= 0) return '#f8fafc';
      const r = Math.max(0, Math.min(1, ratio));
      // Interpolación azul corporativo: #dbeafe (219,234,254) -> #1e3a8a (30,58,138)
      const c1 = [219, 234, 254];
      const c2 = [30, 58, 138];
      const rr = Math.round(c1[0] + (c2[0] - c1[0]) * r);
      const gg = Math.round(c1[1] + (c2[1] - c1[1]) * r);
      const bb = Math.round(c1[2] + (c2[2] - c1[2]) * r);
      return `rgb(${{rr}},${{gg}},${{bb}})`;
    }}

    function truncateLabel(str, maxLen) {{
      const s = String(str || '');
      return s.length > maxLen ? s.slice(0, maxLen - 1) + '…' : s;
    }}

    function renderSVGChart(containerEl, legendEl, agg, opts = {{}}) {{
      if (!containerEl) return;
      const W = opts.width || 980;
      const isCompact = Boolean(opts.compact);
      let chartType = opts.chartType || 'stacked_bar';
      const hiddenSet = opts.hiddenSeries || new Set();
      const visibleSeries = agg.seriesList.filter(s => !hiddenSet.has(s));
      const {{ categories, seriesList, values, cellsDetail, metric, xAxis, seriesBy }} = agg;

      if (categories.length === 0) {{
        containerEl.innerHTML = `
          <svg xmlns="http://www.w3.org/2000/svg" width="${{W}}" height="220" viewBox="0 0 ${{W}} 220" style="width:100%;max-width:${{W}}px;height:auto;display:block;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
            <rect width="100%" height="100%" fill="#ffffff"/>
            <text x="${{W / 2}}" y="110" text-anchor="middle" fill="#64748b" font-size="13" font-weight="600">No hay datos coincidentes con los filtros seleccionados.</text>
          </svg>`;
        if (legendEl) legendEl.classList.add('hidden');
        return;
      }}

      const colorMap = {{}};
      seriesList.forEach((s, i) => {{ colorMap[s] = getSeriesColor(s, i); }});

      // Renderizar leyenda interactiva si hay desglose
      if (legendEl) {{
        if (seriesList.length > 1 || (seriesList.length === 1 && seriesList[0] !== 'Total')) {{
          legendEl.classList.remove('hidden');
          legendEl.innerHTML = seriesList.map(s => {{
            const muted = hiddenSet.has(s) ? ' muted' : '';
            const c = colorMap[s];
            return `
              <span class="legend-item${{muted}}" onclick="${{opts.onToggleSeries ? opts.onToggleSeries + "('" + escapeHtml(s) + "')" : ''}}" title="Clic para mostrar/ocultar serie">
                <span class="legend-swatch" style="background:${{c}};"></span>
                <span>${{escapeHtml(truncateLabel(s, 36))}}</span>
              </span>`;
          }}).join('');
        }} else {{
          legendEl.innerHTML = '';
          legendEl.classList.add('hidden');
        }}
      }}

      // Si eligieron stacked_100 sin series, forzamos stacked_bar
      if (chartType === 'stacked_100' && visibleSeries.length <= 1) chartType = 'stacked_bar';
      const canStack = (metric !== 'prom_pals') || visibleSeries.length <= 1;
      if ((chartType === 'stacked_bar' || chartType === 'stacked_100') && !canStack) {{
        chartType = 'grouped_bar';
      }}

      const headerTitle = opts.chartTitle || '';
      const headerHeight = headerTitle ? 38 : 10;

      // Filtrabilidad por clic en eje X (evitando 'Otros' que agrupa varios partidos)
      const filterableX = new Set(['anio', 'prov', 'partido', 'termino', 'camara', 'ley']);
      const getFilterMeta = (xk, sk) => {{
        if (filterableX.has(xAxis) && !(xAxis === 'partido' && xk === 'Otros')) {{
          return {{ fKey: xAxis, fVal: xk }};
        }}
        return {{ fKey: null, fVal: null }};
      }};

      const buildTooltipExtra = (xk, sk, det, pctStr = '') => {{
        const parts = [];
        if ((metric === 'ints_banca' || metric === 'pals_banca') && xAxis === 'prov' && BANCAS_DIP[xk]) {{
          parts.push(`${{det.ints.toLocaleString('es-AR')}} ints. totales ÷ ${{BANCAS_DIP[xk]}} diputados de ${{xk}}`);
        }} else {{
          parts.push(`${{det.ints.toLocaleString('es-AR')}} ints. · ${{det.pals.toLocaleString('es-AR')}} pal.`);
          if (xAxis === 'prov' && BANCAS_DIP[xk]) {{
            parts.push(`${{(det.ints / BANCAS_DIP[xk]).toFixed(2).replace('.', ',')}} ints./dip. (${{BANCAS_DIP[xk]}} dip.)`);
          }}
        }}
      if (pctStr) parts.push(`${{pctStr.includes(' ') ? pctStr.replace(' ', '% ') : pctStr + '%'}}`);
        if ((xk === 'Otros' || sk === 'Otros') && det.otrosDetalle) {{
          const topO = Object.entries(det.otrosDetalle)
            .sort((a, b) => b[1] - a[1])
            .slice(0, 4)
            .map(([pNm, c]) => `${{pNm}} (${{c}})`)
            .join(', ');
          if (topO) parts.push(`Otros: ${{topO}}`);
        }}
        return parts.join(' · ');
      }};

      let svgBody = '';
      let H = opts.height || (isCompact ? 275 : 390);

      // ---------------------------
      // MODO 1: MAPA DE CALOR (HEATMAP)
      // ---------------------------
      if (chartType === 'heatmap') {{
        const cols = visibleSeries.length > 0 ? visibleSeries : ['Total'];
        const maxCatLen = Math.max(8, ...categories.map(c => String(c).length));
        const marginL = Math.min(230, Math.max(105, Math.round(maxCatLen * 6.4)));
        const marginR = 24;
        const marginT = headerHeight + 16;
        const marginB = 105;
        const rowH = Math.max(24, Math.min(34, Math.floor(340 / categories.length)));
        H = marginT + categories.length * rowH + marginB;
        const plotW = W - marginL - marginR;
        const colW = plotW / Math.max(1, cols.length);

        let maxCell = 0;
        for (const xk of categories) {{
          for (const sk of cols) {{
            const v = (values[xk] && values[xk][sk]) || 0;
            if (v > maxCell) maxCell = v;
          }}
        }}

        categories.forEach((xk, ri) => {{
          const ry = marginT + ri * rowH;
          svgBody += `<text x="${{marginL - 8}}" y="${{ry + rowH / 2 + 4}}" text-anchor="end" font-size="11" font-weight="600" fill="#334155">${{escapeHtml(truncateLabel(xk, 32))}}</text>`;
          let rowSum = 0;
          cols.forEach(sk => {{ rowSum += (values[xk] && values[xk][sk]) || 0; }});

          cols.forEach((sk, ci) => {{
            const cx = marginL + ci * colW;
            const v = (values[xk] && values[xk][sk]) || 0;
            const det = (cellsDetail[xk] && cellsDetail[xk][sk]) || {{ ints: 0, pals: 0 }};
            const ratio = maxCell > 0 ? (v / maxCell) : 0;
            const fillCol = interpolateHeatColor(ratio);
            const txtCol = ratio > 0.52 ? '#ffffff' : '#0f172a';
            const fMeta = getFilterMeta(xk, sk);
            const pctRow = rowSum > 0 ? ((v / rowSum) * 100).toFixed(1) : '0.0';
            const tid = registerTooltipMeta({{
              title: xk,
              series: sk === 'Total' ? METRIC_LABELS[metric] : sk,
              valStr: formatMetricVal(v, metric, false) + ' ' + METRIC_LABELS[metric],
              extra: buildTooltipExtra(xk, sk, det, pctRow + ' fila'),
              fKey: fMeta.fKey,
              fVal: fMeta.fVal
            }});
            svgBody += `<rect class="svg-interactive" data-tid="${{tid}}" x="${{cx + 1}}" y="${{ry + 1}}" width="${{Math.max(4, colW - 2)}}" height="${{rowH - 2}}" rx="4" fill="${{fillCol}}" stroke="#e2e8f0" stroke-width="1"/>`;
            if (colW >= 34 && v > 0) {{
              svgBody += `<text pointer-events="none" x="${{cx + colW / 2}}" y="${{ry + rowH / 2 + 4}}" text-anchor="middle" font-size="10.5" font-weight="700" fill="${{txtCol}}">${{formatMetricVal(v, metric, true)}}</text>`;
            }}
          }});
        }});

        const baseY = marginT + categories.length * rowH;
        cols.forEach((sk, ci) => {{
          const tx = marginL + ci * colW + colW / 2;
          const ty = baseY + 12;
          svgBody += `<text x="${{tx}}" y="${{ty}}" transform="rotate(-35 ${{tx}} ${{ty}})" text-anchor="end" font-size="11" font-weight="700" fill="#1e293b">${{escapeHtml(truncateLabel(sk, 24))}}</text>`;
        }});

      // ---------------------------
      // MODO 2: BARRAS HORIZONTALES
      // ---------------------------
      }} else if (chartType === 'horiz_bar') {{
        const maxCatLen = Math.max(8, ...categories.map(c => String(c).length));
        const marginL = isCompact ? Math.min(145, Math.max(90, Math.round(maxCatLen * 6.0))) : Math.min(240, Math.max(115, Math.round(maxCatLen * 6.5)));
        const marginR = 64;
        const marginT = headerHeight + 10;
        const marginB = 34;
        const rowH = isCompact ? Math.max(20, Math.min(26, Math.floor(215 / categories.length))) : Math.max(24, Math.min(34, Math.floor(390 / categories.length)));
        H = Math.max(isCompact ? 245 : 300, marginT + categories.length * rowH + marginB);
        const plotW = W - marginL - marginR;

        let maxX = 0;
        categories.forEach(xk => {{
          let sSum = 0;
          visibleSeries.forEach(sk => {{
            const v = (values[xk] && values[xk][sk]) || 0;
            if (canStack) sSum += v;
            else if (v > maxX) maxX = v;
          }});
          if (canStack && sSum > maxX) maxX = sSum;
        }});
        const ticks = niceTicks(maxX, 5);
        const domainMax = ticks[ticks.length - 1] || 1;
        const xScale = v => marginL + (v / domainMax) * plotW;

        // Grilla vertical
        ticks.forEach(tv => {{
          const gx = xScale(tv);
          svgBody += `<line x1="${{gx}}" y1="${{marginT}}" x2="${{gx}}" y2="${{H - marginB}}" stroke="#e2e8f0" stroke-dasharray="3,3" stroke-width="1"/>`;
          svgBody += `<text x="${{gx}}" y="${{H - marginB + 16}}" text-anchor="middle" font-size="10.5" fill="#64748b">${{formatMetricVal(tv, metric, true)}}</text>`;
        }});

        categories.forEach((xk, idx) => {{
          const ry = marginT + idx * rowH;
          const barH = Math.max(10, Math.min(20, rowH - 8));
          const barY = ry + (rowH - barH) / 2;
          svgBody += `<text x="${{marginL - 8}}" y="${{ry + rowH / 2 + 4}}" text-anchor="end" font-size="${{isCompact ? 10.5 : 11.5}}" font-weight="600" fill="#1e293b">${{escapeHtml(truncateLabel(xk, isCompact ? 20 : 34))}}</text>`;

          let rowTotal = 0;
          visibleSeries.forEach(sk => {{ rowTotal += (values[xk] && values[xk][sk]) || 0; }});

          let curX = marginL;
          visibleSeries.forEach((sk, si) => {{
            const v = (values[xk] && values[xk][sk]) || 0;
            if (v <= 0) return;
            const wBar = (v / domainMax) * plotW;
            const det = (cellsDetail[xk] && cellsDetail[xk][sk]) || {{ ints: 0, pals: 0 }};
            const fMeta = getFilterMeta(xk, sk);
            const pct = rowTotal > 0 ? ((v / rowTotal) * 100).toFixed(1) : '100.0';
            const tid = registerTooltipMeta({{
              title: xk,
              series: sk === 'Total' ? METRIC_LABELS[metric] : sk,
              valStr: formatMetricVal(v, metric, false) + ' ' + METRIC_LABELS[metric],
              extra: buildTooltipExtra(xk, sk, det, pct + ' fila'),
              fKey: fMeta.fKey,
              fVal: fMeta.fVal
            }});
            svgBody += `<rect class="svg-interactive" data-tid="${{tid}}" x="${{curX.toFixed(1)}}" y="${{barY.toFixed(1)}}" width="${{Math.max(1.5, wBar).toFixed(1)}}" height="${{barH}}" fill="${{colorMap[sk]}}" rx="2"/>`;
            curX += wBar;
          }});

          if (rowTotal > 0) {{
            svgBody += `<text x="${{(curX + 5).toFixed(1)}}" y="${{ry + rowH / 2 + 4}}" font-size="10.5" font-weight="700" fill="#334155">${{formatMetricVal(rowTotal, metric, true)}}</text>`;
          }}
        }});

      // ---------------------------
      // MODO 3: BARRAS VERTICALES (AGRUPADAS / APILADAS / 100%) Y LÍNEAS
      // ---------------------------
      }} else {{
        const isRotX = (xAxis !== 'anio' && categories.length > 5);
        const marginL = isCompact ? 50 : 62;
        const marginR = 20;
        const marginT = headerHeight + 18;
        const marginB = isRotX ? (isCompact ? 68 : 88) : 40;
        const plotW = W - marginL - marginR;
        const plotH = H - marginT - marginB;
        const bandW = plotW / Math.max(1, categories.length);

        let maxY = 0;
        if (chartType === 'stacked_100') {{
          maxY = 100;
        }} else if (chartType === 'stacked_bar') {{
          categories.forEach(xk => {{
            let sum = 0;
            visibleSeries.forEach(sk => {{ sum += (values[xk] && values[xk][sk]) || 0; }});
            if (sum > maxY) maxY = sum;
          }});
        }} else {{
          categories.forEach(xk => {{
            visibleSeries.forEach(sk => {{
              const v = (values[xk] && values[xk][sk]) || 0;
              if (v > maxY) maxY = v;
            }});
          }});
        }}

        const ticks = chartType === 'stacked_100' ? [0, 25, 50, 75, 100] : niceTicks(maxY, 5);
        const domainMax = ticks[ticks.length - 1] || 1;
        const yScale = v => marginT + plotH - (v / domainMax) * plotH;

        // Grilla horizontal
        ticks.forEach(tv => {{
          const gy = yScale(tv);
          const lbl = chartType === 'stacked_100' ? `${{tv}}%` : formatMetricVal(tv, metric, true);
          svgBody += `<line x1="${{marginL}}" y1="${{gy.toFixed(1)}}" x2="${{W - marginR}}" y2="${{gy.toFixed(1)}}" stroke="#e2e8f0" stroke-dasharray="3,3" stroke-width="1"/>`;
          svgBody += `<text x="${{marginL - 7}}" y="${{(gy + 4).toFixed(1)}}" text-anchor="end" font-size="10.5" fill="#64748b">${{lbl}}</text>`;
        }});

        // Eje X baseline
        svgBody += `<line x1="${{marginL}}" y1="${{marginT + plotH}}" x2="${{W - marginR}}" y2="${{marginT + plotH}}" stroke="#94a3b8" stroke-width="1"/>`;

        if (chartType === 'line') {{
          visibleSeries.forEach(sk => {{
            const col = colorMap[sk];
            const pts = [];
            categories.forEach((xk, ci) => {{
              const v = (values[xk] && values[xk][sk]) || 0;
              const cx = marginL + ci * bandW + bandW / 2;
              const cy = yScale(v);
              pts.push([cx, cy, v, xk]);
            }});
            if (pts.length > 0) {{
              if (visibleSeries.length === 1) {{
                const areaD = `M ${{pts[0][0].toFixed(1)}} ${{(marginT + plotH).toFixed(1)}} ` +
                  pts.map(p => `L ${{p[0].toFixed(1)}} ${{p[1].toFixed(1)}}`).join(' ') +
                  ` L ${{pts[pts.length - 1][0].toFixed(1)}} ${{(marginT + plotH).toFixed(1)}} Z`;
                svgBody += `<path d="${{areaD}}" fill="${{col}}" fill-opacity="0.10"/>`;
              }}
              const lineD = pts.map((p, idx) => `${{idx === 0 ? 'M' : 'L'}} ${{p[0].toFixed(1)}} ${{p[1].toFixed(1)}}`).join(' ');
              svgBody += `<path d="${{lineD}}" fill="none" stroke="${{col}}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>`;

              pts.forEach(([cx, cy, v, xk]) => {{
                const det = (cellsDetail[xk] && cellsDetail[xk][sk]) || {{ ints: 0, pals: 0 }};
                const fMeta = getFilterMeta(xk, sk);
                const tid = registerTooltipMeta({{
                  title: xk,
                  series: sk === 'Total' ? METRIC_LABELS[metric] : sk,
                  valStr: formatMetricVal(v, metric, false) + ' ' + METRIC_LABELS[metric],
                  extra: buildTooltipExtra(xk, sk, det, ''),
                  fKey: fMeta.fKey,
                  fVal: fMeta.fVal
                }});
                svgBody += `<circle class="svg-interactive" data-tid="${{tid}}" cx="${{cx.toFixed(1)}}" cy="${{cy.toFixed(1)}}" r="${{isCompact ? 3.8 : 4.5}}" fill="${{col}}" stroke="#ffffff" stroke-width="1.5"/>`;
                if (visibleSeries.length === 1 && v > 0 && categories.length <= 15) {{
                  svgBody += `<text pointer-events="none" x="${{cx.toFixed(1)}}" y="${{(cy - 8).toFixed(1)}}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#1e293b">${{formatMetricVal(v, metric, true)}}</text>`;
                }}
              }});
            }}
          }});
        }} else {{
          // Barras verticales: stacked_bar, stacked_100 o grouped_bar
          categories.forEach((xk, ci) => {{
            const bxCenter = marginL + ci * bandW + bandW / 2;
            let rowTotal = 0;
            visibleSeries.forEach(sk => {{ rowTotal += (values[xk] && values[xk][sk]) || 0; }});

            if (chartType === 'stacked_bar' || chartType === 'stacked_100') {{
              const barW = Math.max(8, Math.min(46, bandW * 0.64));
              const bx = bxCenter - barW / 2;
              let cumV = 0;
              visibleSeries.forEach(sk => {{
                const rawV = (values[xk] && values[xk][sk]) || 0;
                if (rawV <= 0) return;
                const plotV = chartType === 'stacked_100' ? (rowTotal > 0 ? (rawV / rowTotal) * 100 : 0) : rawV;
                const yTop = yScale(cumV + plotV);
                const yBot = yScale(cumV);
                const bh = Math.max(1, yBot - yTop);
                const det = (cellsDetail[xk] && cellsDetail[xk][sk]) || {{ ints: 0, pals: 0 }};
                const fMeta = getFilterMeta(xk, sk);
                const pct = rowTotal > 0 ? ((rawV / rowTotal) * 100).toFixed(1) : '100.0';
                const tid = registerTooltipMeta({{
                  title: xk,
                  series: sk === 'Total' ? METRIC_LABELS[metric] : sk,
                  valStr: formatMetricVal(rawV, metric, false) + ' ' + METRIC_LABELS[metric],
                  extra: buildTooltipExtra(xk, sk, det, pct),
                  fKey: fMeta.fKey,
                  fVal: fMeta.fVal
                }});
                svgBody += `<rect class="svg-interactive" data-tid="${{tid}}" x="${{bx.toFixed(1)}}" y="${{yTop.toFixed(1)}}" width="${{barW.toFixed(1)}}" height="${{bh.toFixed(1)}}" fill="${{colorMap[sk]}}" rx="1.5"/>`;
                cumV += plotV;
              }});
              if (rowTotal > 0 && categories.length <= 16 && chartType === 'stacked_bar') {{
                const topY = yScale(cumV) - 5;
                svgBody += `<text pointer-events="none" x="${{bxCenter.toFixed(1)}}" y="${{topY.toFixed(1)}}" text-anchor="middle" font-size="${{isCompact ? 9.5 : 10.5}}" font-weight="700" fill="#1e293b">${{formatMetricVal(rowTotal, metric, true)}}</text>`;
              }}
            }} else {{
              // grouped_bar
              const nS = Math.max(1, visibleSeries.length);
              const groupW = Math.max(10, Math.min(54, bandW * 0.72));
              const subW = Math.max(3, (groupW - (nS - 1) * 2) / nS);
              const startX = bxCenter - groupW / 2;
              visibleSeries.forEach((sk, si) => {{
                const rawV = (values[xk] && values[xk][sk]) || 0;
                if (rawV <= 0) return;
                const yTop = yScale(rawV);
                const bh = Math.max(1, (marginT + plotH) - yTop);
                const sx = startX + si * (subW + 2);
                const det = (cellsDetail[xk] && cellsDetail[xk][sk]) || {{ ints: 0, pals: 0 }};
                const fMeta = getFilterMeta(xk, sk);
                const tid = registerTooltipMeta({{
                  title: xk,
                  series: sk === 'Total' ? METRIC_LABELS[metric] : sk,
                  valStr: formatMetricVal(rawV, metric, false) + ' ' + METRIC_LABELS[metric],
                  extra: buildTooltipExtra(xk, sk, det, ''),
                  fKey: fMeta.fKey,
                  fVal: fMeta.fVal
                }});
                svgBody += `<rect class="svg-interactive" data-tid="${{tid}}" x="${{sx.toFixed(1)}}" y="${{yTop.toFixed(1)}}" width="${{subW.toFixed(1)}}" height="${{bh.toFixed(1)}}" fill="${{colorMap[sk]}}" rx="2"/>`;
                if (nS === 1 && categories.length <= 16) {{
                  svgBody += `<text pointer-events="none" x="${{(sx + subW / 2).toFixed(1)}}" y="${{(yTop - 5).toFixed(1)}}" text-anchor="middle" font-size="${{isCompact ? 9.5 : 10.5}}" font-weight="700" fill="#1e293b">${{formatMetricVal(rawV, metric, true)}}</text>`;
                }}
              }});
            }}
          }});
        }}

        // Etiquetas del Eje X
        categories.forEach((xk, ci) => {{
          const tx = marginL + ci * bandW + bandW / 2;
          const ty = marginT + plotH + (isRotX ? 12 : 17);
          const lblTxt = truncateLabel(xk, isRotX ? (isCompact ? 16 : 22) : 14);
          if (isRotX) {{
            svgBody += `<text x="${{tx.toFixed(1)}}" y="${{ty}}" transform="rotate(-35 ${{tx.toFixed(1)}} ${{ty}})" text-anchor="end" font-size="${{isCompact ? 10 : 11}}" font-weight="600" fill="#334155">${{escapeHtml(lblTxt)}}</text>`;
          }} else {{
            svgBody += `<text x="${{tx.toFixed(1)}}" y="${{ty}}" text-anchor="middle" font-size="${{isCompact ? 10.5 : 11.5}}" font-weight="700" fill="#334155">${{escapeHtml(lblTxt)}}</text>`;
          }}
        }});
      }}

      let headerSvg = '';
      if (headerTitle) {{
        headerSvg = `
          <text x="16" y="21" font-size="13.5" font-weight="800" fill="#0f172a">${{escapeHtml(headerTitle)}}</text>
          ${{opts.chartSub ? `<text x="16" y="34" font-size="10.5" fill="#64748b">${{escapeHtml(opts.chartSub)}}</text>` : ''}}
        `;
      }}

      containerEl.innerHTML = `
        <svg xmlns="http://www.w3.org/2000/svg" width="${{W}}" height="${{H}}" viewBox="0 0 ${{W}} ${{H}}" style="width:100%;max-width:${{W}}px;height:auto;display:block;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
          <rect width="100%" height="100%" fill="#ffffff"/>
          ${{headerSvg}}
          ${{svgBody}}
        </svg>`;
    }}

    function renderCustomChartDataTable(agg) {{
      const wrap = document.getElementById('custom-chart-table-wrap');
      if (!wrap) return;
      const visibleSeries = agg.seriesList.filter(s => !hiddenCustomSeries.has(s));
      const cols = visibleSeries.length > 0 ? visibleSeries : ['Total'];
      const isProvBanca = (agg.xAxis === 'prov' && (agg.metric === 'ints_banca' || agg.metric === 'pals_banca'));
      const headerCols = cols.map(s => `<th class="text-right">${{escapeHtml(s)}}</th>`).join('');
      const showTotalCol = cols.length > 1 && agg.metric !== 'prom_pals';

      let grandTotal = 0;
      const rowSums = {{}};
      const rowRawInts = {{}};
      agg.categories.forEach(xk => {{
        let rt = 0;
        let ri = 0;
        cols.forEach(sk => {{
          rt += (agg.values[xk] && agg.values[xk][sk]) || 0;
          ri += (agg.cellsDetail[xk] && agg.cellsDetail[xk][sk] && agg.cellsDetail[xk][sk].ints) || 0;
        }});
        rowSums[xk] = rt;
        rowRawInts[xk] = ri;
        grandTotal += rt;
      }});

      const bodyHtml = agg.categories.map(xk => {{
        const tds = cols.map(sk => {{
          const v = (agg.values[xk] && agg.values[xk][sk]) || 0;
          return `<td class="text-right mono">${{formatMetricVal(v, agg.metric, false)}}</td>`;
        }}).join('');
        const pct = grandTotal > 0 ? ((rowSums[xk] / grandTotal) * 100).toFixed(1) : '0.0';
        const totTd = showTotalCol ? `<td class="text-right mono" style="font-weight:800;">${{formatMetricVal(rowSums[xk], agg.metric, false)}}</td>` : '';
        const dipTd = isProvBanca
          ? `<td class="text-right mono" style="color:var(--text-secondary);">${{BANCAS_DIP[xk] || '—'}}</td><td class="text-right mono" style="color:var(--text-secondary);">${{rowRawInts[xk].toLocaleString('es-AR')}}</td>`
          : '';
        return `
          <tr>
            <td style="font-weight:700;">${{escapeHtml(xk)}}</td>
            ${{dipTd}}
            ${{tds}}
            ${{totTd}}
            <td class="text-right mono" style="color:var(--text-muted);">${{pct}}%</td>
          </tr>`;
      }}).join('');

      wrap.innerHTML = `
        <table>
          <thead>
            <tr>
              <th>${{escapeHtml(AXIS_LABELS[agg.xAxis] || agg.xAxis)}}</th>
              ${{isProvBanca ? '<th class="text-right">Diputados</th><th class="text-right">Ints. Brutas</th>' : ''}}
              ${{headerCols}}
              ${{showTotalCol ? '<th class="text-right">Total Fila</th>' : ''}}
              <th class="text-right">%</th>
            </tr>
          </thead>
          <tbody>${{bodyHtml}}</tbody>
        </table>`;
    }}

    function getBuilderConfig() {{
      return {{
        chartId: 'custom',
        metric: document.getElementById('cb-metric')?.value || 'ints',
        xAxis: document.getElementById('cb-xaxis')?.value || 'anio',
        seriesBy: document.getElementById('cb-series')?.value || 'camara',
        chartType: document.getElementById('cb-type')?.value || 'stacked_bar',
        topN: document.getElementById('cb-topn')?.value || '12',
        excludeNoId: Boolean(document.getElementById('cb-exclude-noid')?.checked),
        maxSeries: 7
      }};
    }}

    function applyChartPreset(presetKey) {{
      const p = CHART_PRESETS[presetKey];
      if (!p) return;
      document.querySelectorAll('#chart-presets-bar .preset-pill').forEach(el => el.classList.remove('active'));
      const activeBtn = document.getElementById('preset-' + presetKey);
      if (activeBtn) activeBtn.classList.add('active');

      document.getElementById('cb-metric').value = p.metric;
      document.getElementById('cb-xaxis').value = p.xAxis;
      document.getElementById('cb-series').value = p.seriesBy;
      document.getElementById('cb-type').value = p.chartType;
      document.getElementById('cb-topn').value = p.topN;
      document.getElementById('cb-exclude-noid').checked = Boolean(p.excludeNoId);

      hiddenCustomSeries.clear();
      lastChartAxisSignature = p.xAxis + '|' + p.seriesBy;
      lastXAxisVal = p.xAxis;
      renderCustomChart(p.title);
    }}

    function onChartControlChange() {{
      document.querySelectorAll('#chart-presets-bar .preset-pill').forEach(el => el.classList.remove('active'));
      const xSel = document.getElementById('cb-xaxis');
      const mSel = document.getElementById('cb-metric');
      const topSel = document.getElementById('cb-topn');
      if (xSel && xSel.value === 'prov' && lastXAxisVal !== 'prov') {{
        if (mSel && mSel.value === 'ints') mSel.value = 'ints_banca';
        if (topSel) topSel.value = '0';
      }} else if (xSel && xSel.value === 'partido' && lastXAxisVal !== 'partido') {{
        if (topSel) topSel.value = '0';
      }}
      lastXAxisVal = xSel ? xSel.value : 'anio';

      const cfg = getBuilderConfig();
      const sig = cfg.xAxis + '|' + cfg.seriesBy;
      if (sig !== lastChartAxisSignature) {{
        hiddenCustomSeries.clear();
        lastChartAxisSignature = sig;
      }}
      renderCustomChart();
    }}

    function toggleCustomSeries(seriesName) {{
      if (hiddenCustomSeries.has(seriesName)) hiddenCustomSeries.delete(seriesName);
      else hiddenCustomSeries.add(seriesName);
      renderCustomChart(null, true);
    }}

    function renderCustomChart(overrideTitle = null, skipDropdownRebuild = false) {{
      const cfg = getBuilderConfig();
      if (!skipDropdownRebuild) {{
        renderChartDropdownBar('custom-chart-dropdowns', 'custom', cfg);
      }}
      const agg = aggregateChartData(filteredRows, cfg);
      LAST_CUSTOM_CHART_DATA = agg;

      const mLbl = METRIC_LABELS[cfg.metric] || cfg.metric;
      const xLbl = AXIS_LABELS[cfg.xAxis] || cfg.xAxis;
      const sLbl = (cfg.seriesBy !== 'none' && cfg.seriesBy !== cfg.xAxis)
        ? ` desglosado por ${{AXIS_LABELS[cfg.seriesBy]}}`
        : '';
      const autoTitle = overrideTitle || `${{mLbl}} por ${{xLbl}}${{sLbl}}`;
      const autoSub = `${{agg.totalRowsAnalyzed.toLocaleString('es-AR')}} intervenciones consideradas en el gráfico` +
        (agg.perBancaNote ? ` · ${{agg.perBancaNote}}` : '');

      const titleEl = document.getElementById('cb-active-title');
      const subEl = document.getElementById('cb-active-subtitle');
      if (titleEl) titleEl.textContent = autoTitle;
      if (subEl) subEl.textContent = autoSub;

      renderSVGChart(
        document.getElementById('custom-chart-svg-wrap'),
        document.getElementById('custom-chart-legend'),
        agg,
        {{
          width: 980,
          height: 390,
          compact: false,
          chartType: cfg.chartType,
          hiddenSeries: hiddenCustomSeries,
          onToggleSeries: 'toggleCustomSeries',
          chartTitle: autoTitle,
          chartSub: autoSub
        }}
      );
      renderCustomChartDataTable(agg);
    }}

    function toggleChartTable() {{
      const wrap = document.getElementById('custom-chart-table-wrap');
      const btn = document.getElementById('btn-toggle-chart-table');
      if (!wrap || !btn) return;
      const isHidden = wrap.classList.contains('hidden');
      wrap.classList.toggle('hidden');
      btn.textContent = isHidden ? 'Ocultar tabla de datos' : 'Ver tabla de datos';
    }}

    function getCoreChartConfig(cardNum) {{
      if (cardNum === 1) {{
        const s = document.getElementById('q1-sel')?.value || 'camara';
        return {{
          chartId: 'q1', metric: 'ints', xAxis: 'anio', seriesBy: s,
          chartType: 'stacked_bar', topN: '0', excludeNoId: (s === 'partido' || s === 'prov'),
          svgHeight: 265
        }};
      }}
      if (cardNum === 2) {{
        const s = document.getElementById('q2-sel')?.value || 'camara';
        return {{
          chartId: 'q2', metric: 'pals', xAxis: 'anio', seriesBy: s,
          chartType: 'stacked_bar', topN: '0', excludeNoId: (s === 'partido' || s === 'prov'),
          svgHeight: 265
        }};
      }}
      if (cardNum === 3) {{
        const s = document.getElementById('q3-sel')?.value || 'ints_banca';
        const cfgMap = {{
          ints_banca: {{ metric: 'ints_banca', seriesBy: 'partido' }},
          pals_banca: {{ metric: 'pals_banca', seriesBy: 'partido' }},
          ints_partido: {{ metric: 'ints', seriesBy: 'partido' }},
          pals_partido: {{ metric: 'pals', seriesBy: 'partido' }},
          ints_camara: {{ metric: 'ints_banca', seriesBy: 'camara' }}
        }};
        const picked = cfgMap[s] || cfgMap.ints_banca;
        return {{
          chartId: 'q3', metric: picked.metric, xAxis: 'prov', seriesBy: picked.seriesBy,
          chartType: 'horiz_bar', topN: '0', excludeNoId: true, svgHeight: 295
        }};
      }}
      const s = document.getElementById('q4-sel')?.value || 'ints_prov';
      const cfgMap4 = {{
        ints_prov: {{ metric: 'ints', xAxis: 'partido', seriesBy: 'prov', chartType: 'horiz_bar' }},
        pals_prov: {{ metric: 'pals', xAxis: 'partido', seriesBy: 'prov', chartType: 'horiz_bar' }},
        ints_camara: {{ metric: 'ints', xAxis: 'partido', seriesBy: 'camara', chartType: 'horiz_bar' }},
        ints_anio: {{ metric: 'ints', xAxis: 'anio', seriesBy: 'partido', chartType: 'line' }}
      }};
      const picked4 = cfgMap4[s] || cfgMap4.ints_prov;
      return {{
        chartId: 'q4', metric: picked4.metric, xAxis: picked4.xAxis, seriesBy: picked4.seriesBy,
        chartType: picked4.chartType, topN: '0', excludeNoId: true, svgHeight: 295
      }};
    }}

    function renderCoreChart(cardNum, rebuildDropdowns = true) {{
      const cfg = getCoreChartConfig(cardNum);
      if (rebuildDropdowns) {{
        renderChartDropdownBar(`q${{cardNum}}-dropdowns`, cfg.chartId, cfg);
      }}
      const agg = aggregateChartData(filteredRows, cfg);
      renderSVGChart(
        document.getElementById(`q${{cardNum}}-svg`),
        document.getElementById(`q${{cardNum}}-legend`),
        agg,
        {{ width: 560, height: cfg.svgHeight, compact: true, chartType: cfg.chartType }}
      );
    }}

    function renderSingleChartById(chartId) {{
      if (chartId === 'custom') {{
        renderCustomChart(null, true);
      }} else if (chartId.startsWith('q')) {{
        const num = parseInt(chartId.slice(1), 10);
        if (num >= 1 && num <= 4) renderCoreChart(num, false);
      }}
    }}

    function renderFourCoreCharts() {{
      for (let i = 1; i <= 4; i++) {{
        renderCoreChart(i, true);
      }}
    }}

    function promoteCoreChart(cardNum) {{
      const cfg = getCoreChartConfig(cardNum);
      if (!cfg) return;
      const srcMap = CHART_FILTERS[cfg.chartId];
      if (srcMap && CHART_FILTERS.custom) {{
        for (const dim of CHART_DIMS) {{
          CHART_FILTERS.custom[dim] = {{
            selected: new Set(srcMap[dim].selected),
            groupOtros: Boolean(srcMap[dim].groupOtros),
            search: ''
          }};
        }}
      }}
      document.getElementById('cb-metric').value = cfg.metric;
      document.getElementById('cb-xaxis').value = cfg.xAxis;
      document.getElementById('cb-series').value = cfg.seriesBy;
      document.getElementById('cb-type').value = cfg.chartType;
      document.getElementById('cb-topn').value = cfg.topN;
      document.getElementById('cb-exclude-noid').checked = Boolean(cfg.excludeNoId);
      lastXAxisVal = cfg.xAxis;
      onChartControlChange();
      document.getElementById('custom-builder-card')?.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
    }}

    function renderChartsTab() {{
      TOOLTIP_META = {{}};
      tooltipSeq = 0;
      renderCustomChart();
      renderFourCoreCharts();
    }}

    function downloadChartPNG() {{
      const svgEl = document.querySelector('#custom-chart-svg-wrap svg');
      if (!svgEl) return;
      const w = parseInt(svgEl.getAttribute('width') || '980', 10);
      const h = parseInt(svgEl.getAttribute('height') || '390', 10);
      const scale = 2;
      const svgData = new XMLSerializer().serializeToString(svgEl);
      const svgBlob = new Blob([svgData], {{ type: 'image/svg+xml;charset=utf-8' }});
      const url = URL.createObjectURL(svgBlob);
      const img = new Image();
      img.onload = function () {{
        const canvas = document.createElement('canvas');
        canvas.width = w * scale;
        canvas.height = h * scale;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        URL.revokeObjectURL(url);
        const a = document.createElement('a');
        a.download = 'grafico_politica_comercial_1929_1939.png';
        a.href = canvas.toDataURL('image/png');
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
      }};
      img.src = url;
    }}

    function exportChartDataCSV() {{
      const agg = LAST_CUSTOM_CHART_DATA;
      if (!agg || !agg.categories.length) return;
      const visibleSeries = agg.seriesList.filter(s => !hiddenCustomSeries.has(s));
      const cols = visibleSeries.length > 0 ? visibleSeries : ['Total'];
      const xLbl = AXIS_LABELS[agg.xAxis] || agg.xAxis;
      const headers = [xLbl, ...cols, 'Total_Fila'];
      const rowsCsv = [headers.map(h => `"${{String(h).replace(/"/g, '""')}}"`).join(',')];

      for (const xk of agg.categories) {{
        let rSum = 0;
        const vals = cols.map(sk => {{
          const v = (agg.values[xk] && agg.values[xk][sk]) || 0;
          rSum += v;
          return Number.isInteger(v) ? v : v.toFixed(2);
        }});
        const totStr = Number.isInteger(rSum) ? rSum : rSum.toFixed(2);
        rowsCsv.push([`"${{String(xk).replace(/"/g, '""')}}"`, ...vals, totStr].join(','));
      }}

      const blob = new Blob(['\\uFEFF' + rowsCsv.join('\\n')], {{ type: 'text/csv;charset=utf-8;' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'datos_grafico_politica_comercial.csv';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }}

    // Tooltip flotante y filtro al hacer clic en elementos SVG
    function moveChartTooltip(evt) {{
      const tip = document.getElementById('chart-tooltip');
      if (!tip) return;
      const x = Math.min(window.innerWidth - 335, evt.clientX + 14);
      const y = Math.max(10, evt.clientY - 12);
      tip.style.left = x + 'px';
      tip.style.top = y + 'px';
    }}

    function showChartTooltip(evt, tid) {{
      const meta = TOOLTIP_META[tid];
      const tip = document.getElementById('chart-tooltip');
      if (!meta || !tip) return;
      tip.innerHTML = `
        <div style="font-weight:800;color:#ffffff;margin-bottom:2px;">${{escapeHtml(meta.title)}}</div>
        <div style="color:#93c5fd;font-weight:700;font-size:11px;">${{escapeHtml(meta.series)}}</div>
        <div style="font-size:12.5px;font-weight:800;color:#fef08a;margin:3px 0;">${{escapeHtml(meta.valStr)}}</div>
        <div style="font-size:10.5px;color:#cbd5e1;">${{escapeHtml(meta.extra)}}</div>
        ${{meta.fKey ? '<div style="font-size:10px;color:#94a3b8;margin-top:3px;">Clic para filtrar este criterio</div>' : ''}}
      `;
      tip.classList.remove('hidden');
      moveChartTooltip(evt);
    }}

    function hideChartTooltip() {{
      const tip = document.getElementById('chart-tooltip');
      if (tip) tip.classList.add('hidden');
    }}

    function onSvgElementClick(tid) {{
      const meta = TOOLTIP_META[tid];
      if (!meta || !meta.fKey || !meta.fVal) return;
      hideChartTooltip();
      quickFilter(meta.fKey, meta.fVal);
    }}

    document.addEventListener('DOMContentLoaded', () => {{
      const tabGraf = document.getElementById('tab-graficos');
      if (tabGraf) {{
        tabGraf.addEventListener('mouseover', evt => {{
          const el = evt.target.closest('.svg-interactive');
          if (el && el.dataset.tid) showChartTooltip(evt, el.dataset.tid);
        }});
        tabGraf.addEventListener('mousemove', evt => {{
          const el = evt.target.closest('.svg-interactive');
          if (el && el.dataset.tid) moveChartTooltip(evt);
          else hideChartTooltip();
        }});
        tabGraf.addEventListener('mouseout', evt => {{
          const el = evt.target.closest('.svg-interactive');
          if (el) hideChartTooltip();
        }});
        tabGraf.addEventListener('click', evt => {{
          const el = evt.target.closest('.svg-interactive');
          if (el && el.dataset.tid) onSvgElementClick(el.dataset.tid);
        }});
      }}
      updateDateRangeButtonUI();
      applyFilters();
    }});
  </script>
</body>
</html>
'''


def generar_dashboard_desde_palabras(
    lista_palabras: Optional[List[str]] = None,
    titulo_dashboard: str = "Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y Gráficos",
    subtitulo_dashboard: Optional[str] = None,
    ruta_salida: Optional[str] = None,
    forzar_recarga_supabase: bool = False,
    max_caracteres_extracto: int = 420,
    archivo_palabras: Optional[str] = None,
    ruta_csv: Optional[str] = None,
) -> str:
    """
    Genera el Dashboard HTML interactivo y autocontenido a partir de `lista_palabras`
    o desde `archivo_palabras` (por defecto `Lista temas para delimitar intervenciones de política comercial en general.pdf`),
    y exporta también la tabla analítica CSV con todas las variables e intervenciones completas.
    Si el caché local existe y `forzar_recarga_supabase=False`, opera sin requerir red.
    """
    if lista_palabras is None:
        lista_palabras = cargar_palabras_desde_archivo(archivo_palabras)

    supabase_client = None
    if forzar_recarga_supabase:
        from database_connection import supabase as supabase_client

    if ruta_salida is None:
        ruta_salida = os.path.join(DIR_GRAFICOS, "dashboard_politica_comercial_1929_1939.html")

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

    if ruta_csv:
        exportar_tabla_csv_intervenciones(df, ruta_csv)
    else:
        csv_raiz = os.path.join(RUTA_PADRE, "intervenciones_1929_1939.csv")
        exportar_tabla_csv_intervenciones(df, csv_raiz)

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
        help="Lista de palabras o frases a buscar (ej. --palabras 'Política comercial' 'Exportaciones' 'Aranceles')",
    )
    parser.add_argument(
        "--archivo-palabras",
        type=str,
        default=None,
        help="Ruta a PDF o TXT con palabras/temas (por defecto lee 'Lista temas para delimitar intervenciones de política comercial en general.pdf')",
    )
    parser.add_argument(
        "--titulo",
        type=str,
        default="Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y Gráficos",
        help="Título del dashboard HTML.",
    )
    parser.add_argument(
        "--salida",
        type=str,
        default=os.path.join(DIR_GRAFICOS, "dashboard_politica_comercial_1929_1939.html"),
        help="Ruta del archivo HTML de salida.",
    )
    parser.add_argument(
        "--csv",
        type=str,
        default=None,
        help="Ruta opcional para exportar la tabla analítica CSV (por defecto exporta en raíz del repo y Creacion_graficos/graficos/).",
    )
    parser.add_argument(
        "--recalcular",
        action="store_true",
        help="Fuerza la recarga de las tablas 3NF desde Supabase ignorando el caché local.",
    )
    args = parser.parse_args()

    palabras_a_usar = (
        args.palabras
        if args.palabras
        else cargar_palabras_desde_archivo(args.archivo_palabras)
    )
    generar_dashboard_desde_palabras(
        lista_palabras=palabras_a_usar,
        titulo_dashboard=args.titulo,
        ruta_salida=args.salida,
        forzar_recarga_supabase=args.recalcular,
        archivo_palabras=args.archivo_palabras,
        ruta_csv=args.csv,
    )


if __name__ == "__main__":
    main()
