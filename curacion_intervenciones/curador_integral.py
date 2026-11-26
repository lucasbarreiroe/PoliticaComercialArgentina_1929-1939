#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pipeline integral de verificación y curación sobre `public.intervenciones` (1929–1939).

Combina cuatro etapas reproducibles sin modernizar el vocabulario histórico:
  - Etapa A: Cirugía estructural (apéndices, índices, cornisas, tablas, lecturas y fugas de orador).
  - Etapa B: Reconstrucción selectiva en 4 columnas desde los PDFs originales (workspace + Drive).
  - Etapa C: Reparación ortográfica y de OCR determinística con lista blanca parlamentaria 1929–1939.
  - Etapa D: Revisión lingüística prioritaria mediante las claves Groq/Qwen (`qwen/qwen3.8-27b`).

Uso:
  python curacion_intervenciones/curador_integral.py --preparar
  python curacion_intervenciones/curador_integral.py --qwen
  python curacion_intervenciones/curador_integral.py --exportar-sql
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pandas as pd
from rapidfuzz import fuzz
from spellchecker import SpellChecker

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

SCRATCH_DIR = Path(
    r"C:\Users\Lucas\.gemini\antigravity\brain\ec5b0a4e-3ba0-4697-aaae-82ce55811501\scratch"
)
CACHE_PATH = ROOT_DIR / "Creacion_graficos" / "cache_intervenciones_enriquecidas.pkl.gz"
BACKUP_PATH = SCRATCH_DIR / "backup_intervenciones_pre_curacion.pkl.gz"
POST_ABC_PATH = SCRATCH_DIR / "post_abc_intervenciones.pkl.gz"
CHECKPOINT_QWEN_PATH = SCRATCH_DIR / "curacion_qwen_checkpoint.jsonl"
PATCHES_QWEN_PATH = SCRATCH_DIR / "curacion_qwen_patches.jsonl"
SQL_BATCH_DIR = SCRATCH_DIR / "sql_batches"
RUTA_DRIVE_FUENTES = Path(r"G:\Mi unidad\Fuentes")
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_vTgNeEN3AyB-ESJQ8CRffA_C7-0JW8P"

# ---------------------------------------------------------------------------
# Expresiones regulares de cirugía estructural (Etapa A)
# ---------------------------------------------------------------------------
# Cortes de fin de sesión / apéndices tragados (siempre respetando mayúsculas para no mutilar discursos)
REGEX_APENDICE_FINAL = re.compile(
    r"(?:"
    r"\bLEYES\s+SANCIONADAS(?:\s+(?:EN\s+EL\s+)?PER[IÍ]ODO|\s+LEY\s+N[ÚU]M|\s+Para\s+llenar|\s+N[°º\*»\"]|\s+Dada\s+en\s+la\s+Sala|\s*[\$\d]|$)"
    r"|\bNOMENCL[AÁ]TOR(?:\s+(?:GENERAL|ALFAB[EÉ]TICO|DE\b)|\s*[—\-])"
    r"|\b[IÍ]NDICE\s+(?:GENERAL|ALFAB[EÉ]TICO)\b"
    r"|\bINSERCI[OÓ]N\s+SOLICITADA\b"
    r"|\bRAM[OÓ]N\s+COLUMBA\b"
    r"|\bDirector\s+(?:de|del\s+Cuerpo\s+de)\s+Taqu[ií]grafos\b"
    r"|(?:\b\d{1,3}\s+)?\bASUNTOS\s+ENTRADOS\b"
    r")"
)

REGEX_ENCABEZADO_PROXIMA_SESION = re.compile(
    r"(?:"
    r"(?:—|--|-)\s*En\s+Buenos\s+Aires,\s+a\s+[^\n]{5,120}?siendo\s+la\s+hora\s+\d{1,2}"
    r"|\b\d{1,3}\s*[ªaA°L]?\s*REUNI[OÓ]N[\.\s]*[\—\-]+\s*SESI[OÓ]N\b"
    r"|\bPRESIDENCIA\s+DEL\s+(?:DOCTOR|SEÑOR|INGENIERO)\s+[A-ZÁÉÍÓÚÑ]"
    r")"
)

REGEX_ERA_LA_HORA = re.compile(
    r"[—\-]?\s*Era\s+la\s+(?:hora|liora)\s+\d{1,2}(?:\s+y\s+\d{1,2})?(?:\s*minutos)?\s*[\.\,\*]?",
    re.IGNORECASE,
)

REGEX_CUARTO_INTERMEDIO_ANEXO = re.compile(
    r"([—\-]?\s*Pasa\s+la\s+Honorable\s+C[aá]mara\s+a\s+cuarto\s+intermedio\s+a\s+la\s+(?:hora|liora)\s+\d{1,2}[^\.]*\.)\s*(?=(?:Al\s+me[s8]|Inciso|I\s+|Exp\.|\d))",
    re.IGNORECASE,
)

REGEX_TRAS_PROCEDIMIENTO_MESA = re.compile(
    r"((?:Quedan?\s+a\s+(?:la\s+)?disposici[oó]n\s+de\s+(?:los|las|103)\s+señores\s+(?:diputados|senadores)|"
    r"Quedan\s+invitados\s+los\s+señores\s+(?:diputados|senadores)|"
    r"Como\s+hay\s+oposici[oó]n,\s+se\s+va\s+a\s+continuar\s+dando\s+cuenta\s+de\s+los\s+asuntos\s+entrados|Oportunamente\s+se\s*\.?\s*votar[aá])\.)"
    r"\s*(?=(?:[IVX]{1,4}\s+(?:[A-ZÁÉÍÓÚÑ]|Comunicaci[oó]n|Buenos\s+Aires)|SOLICITUDES?\s+DE\s+PENSI[OÓ]N|PETICIONES\s+PARTICULARES|Al\s+Honorable\s+Congreso|Honorable\s+Congreso\s*:|[—\-]\s*(?:El|La|Los|Las)\s+[A-ZÁÉÍÓÚÑ]))",
    re.IGNORECASE,
)

REGEX_CORNISA_CON_GUION = re.compile(
    r"([A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}\-)\s*(?:(?:\d{1,4}\s+)?(?:CONGRESO|GONGRESO)\s+NACIONAL(?:\s+(?:C[ÁA]MARA|CAMABA)[\-\s]+DE\s+(?:DIPUTADOS|SENADORES))?|(?:C[ÁA]MARA|CAMABA)[\-\s]+DE\s+(?:DIPUTADOS|SENADORES)(?:\s*[\-\.\,]\s*(?:Enero|Febrero|Marzo|Abril|Mayo|Junio|Julio|Agosto|Septiembre|Setiembre|Octubre|Noviembre|Diciembre)\s+\d{1,2}\s+de\s+19[23]\d[\-\.\,]?)?)(?:\s+\d{1,4}[»\*º°]?)?\s*"
)

REGEX_CORNISA_INTERNA = re.compile(
    r"(?:"
    r"(?:(?<=^)|(?<=[\s\.\-\"]))(?:\d{1,4}\s+)?(?:CONGRESO|GONGRESO)\s+NACIONAL(?:\s+(?:C[ÁA]MARA|CAMABA)[\-\s]+DE\s+(?:DIPUTADOS|SENADORES))?(?:\s+\d{1,4})?[\.,;:\"\'»\*º°!\-]*(?=\s|[A-ZÁÉÍÓÚÑ¡¿]|$)"
    r"|(?:(?<=^)|(?<=[\s\.\-\"!¡»]))(?:(?:\d{1,4}[»«\*º°a]?\s+)|(?:Enero|Febrero|Marzo|Abril|Mayo|Junio|Julio|Agosto|Septiembre|Setiembre|Octubre|Noviembre|Diciembre)\s+\d{1,2}\s*(?:[\'º°]|de)?\s*(?:de\s+)?19[23]\d[\.\,\s]*)?(?:C[ÁA]MARA|CAMABA)[\-\s]+DE\s+(?:DIPUTADOS|SENADORES)(?:\s*[\-\.\,;]\s*(?:Enero|Febrero|Marzo|Abril|Mayo|Junio|Julio|Agosto|Septiembre|Setiembre|Octubre|Noviembre|Diciembre)\s+\d{1,2}\s+de\s+19[23]\d[\-\.\,;:]*)?(?:[\s\.\-]*(?:\d{1,4}[»\'\"\*º°!a]{0,3})){0,4}[\.,;:\"\'\!\-»]*(?=\s|[A-ZÁÉÍÓÚÑ¡¿]|$)"
    r"|\b(?:Reuni[oó]n|Beimión)\s+n[uúâ°º]m[\.\,\s]*(?:\d+\b)?(?:\s+(?:(?:C[ÁA]MARA|CAMABA)[\-\s]+DE\s+(?:DIPUTADOS|SENADORES)|(?:Enero|Febrero|Marzo|Abril|Mayo|Junio|Julio|Agosto|Septiembre|Setiembre|Octubre|Noviembre|Diciembre)\s+\d{1,2}\s+de\s+19[23]\d))?"
    r"|\bDIARIO\s+DE\s+SESIONES\b[\.,;:\-]*"
    r")"
)

REGEX_NOTA_PIE = re.compile(
    r"(?:\(\d{1,2}\)\s*V[eé]ase\s+(?:(?:p[aáíi]gs?\.|tomo|detalle|llamada|el\s+ap[eé]ndice|diario|tambi[eé]n|'?\d+)(?:[^\.\n]|(?:p[aáíi]gs?|N[úu]m|t|v)\.){0,160}\.?)|\(\d{1,2}\)\s*Esta\s+numeraci[oó]n\s+corresponde[^\n\.]{0,140}\.?)",
    re.IGNORECASE,
)

REGEX_LISTA_PRESENTES = re.compile(
    r"(?:DIPUTADOS|SENADORES|MINISTROS)\s+PRESENTES\s*:[\s\S]*?(?=\bSUMARIO\b|[—\-]\s*En\s+Buenos\s+Aires|\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ]|$)"
)

REGEX_BLOQUE_SUMARIO = re.compile(
    r"\bSUMARIO\b(?:\s+\d+\s*\.\s*[—\-].*?){1,20}(?=[—\-]\s*En\s+Buenos\s+Aires|\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ]|$)"
)

REGEX_TITULO_MAYUS_AISLADO = re.compile(
    r"(?:^|(?<=[\.\?!»]\s))(?:\d{1,3}\s+)?(?:[A-ZÁÉÍÓÚÑ]{2,}\s+){2,}[A-ZÁÉÍÓÚÑ]{2,}(?=\s+(?:[A-ZÁÉÍÓÚÑ][a-záéíóúñ]|Orden\s+del\s+d[ií]a|[—\-]))"
)

REGEX_LECTURA_SE_LEE = re.compile(
    r"(?:[—\-]\s*Se\s+lee\s*:|\bSr[\.,]\s+(?:Secretario|Prosecretario)[^\.]{0,40}\.\s*[—\-]\s*\(Leyendo\)\s*:)\s*[\s\S]*?(?=(?:\bSr[\.,]\s+(?:Presidente|Secretario|Prosecretario|Ministro|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s*\([^)]+\))?)\s*(?:\.)?\s*[—\-])|[—\-]\s*(?:En\s+consideraci[oó]n|Est[aá]\s+en\s+discusi[oó]n|Se\s+va\s+a\s+votar|Aprobado|Sin\s+observaci[oó]n)|$)"
)

REGEX_PROYECTO_FORMAL = re.compile(
    r"\bPROYECTO\s+DE\s+(?:LEY|RESOLUCI[OÓ]N|DECLARACI[OÓ]N)\s+(?:[^\n]{0,80}?(?:Senado\s+y[\s\.,]*C[aá]mara\s+de\s+[DB]iputad[oa]s|La\s+H\.?\s*C[aá]mara|El\s+Senado\s+de\s+la\s+Naci[oó]n|Art[ií]culo\s+1[\.\º°]))[\s\S]*?(?=(?:\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ][^\.\n]{1,40}\.\s*[—\-])|[—\-]\s*(?:En\s+consideraci[oó]n|A\s+la\s+Comisi[oó]n|Se\s+va\s+a\s+votar)|$)"
)

REGEX_DESPACHO_COMISION = re.compile(
    r"(?:Honorable\s+(?:C[aá]mara|Senado)\s*:\s*)?Vuestra\s+Comisi[oó]n\s+(?:Especial\s+|Interparlamentaria\s+|Investigadora\s+|Bicameral\s+)?(?:de|del)\s+[\s\S]*?(?=(?:\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ][^\.\n]{1,40}\.\s*[—\-])|[—\-]\s*(?:En\s+consideraci[oó]n|Se\s+va\s+a\s+votar)|$)"
)

REGEX_ESCRITO_FUNDAMENTOS = re.compile(
    r"(?:Buenos\s+Aires,\s+[A-Za-z]+\s+\d{1,2}\s+de\s+19\d\d\.?\s*)?(?:Al\s+Honorable\s+Congreso\s+de\s+la\s+Naci[oó]n|Honorable\s+Congreso\s*:)[\s\S]*?(?=(?:\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ][^\.\n]{1,40}\.\s*[—\-])|$)"
)

# Fuga de turno de otro orador embebida en el cuerpo (siempre con raya — / -- / - después de Sr.)
REGEX_FUGA_ORADOR_INTERNA = re.compile(
    r"\s+(?=Sr[\.,]\s+(?:Presidente|Secretario|Prosecretario|Ministro|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)?)(?:\s*\([^\)]{1,30}\))?\s*(?:\.|,)?\s*(?:—-?|--|\-\s*-|-\s+)\s*[¡¿A-ZÁÉÍÓÚÑ\(])"
)

REGEX_PREFIJO_ORADOR = re.compile(
    r"^Sr[\.,]\s+(?:Presidente|Secretario|Prosecretario|Ministro|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)?)(?:\s*\([^\)]{1,30}\))?\s*(?:\.|,)?\s*(?:—-?|--|\-\s*-|-\s+)\s*"
)


def quitar_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c))


def detectar_tabla_en_segmento(texto: str) -> str:
    """Elimina bloques de planillas numéricas, tablas electorales/censales, incisos o hileras de cifras."""
    if not texto:
        return texto

    t = texto
    # Cortamos tablas electorales/censales masivas al cierre conservando todo discurso previo (ej. ID=9974, ID=48535)
    if "Mesa InsVotan" in t or "DISTRIBUCIÓN POBLACIÓN" in t or "GRÁFICO" in t or "GRAFICO" in t:
        t = re.sub(
            r"(?:Mesa\s+InsVotan[\s\S]*|30[»«]\s+C[ÁA]MARA\s+DE\s+SENADORES[\s\S]*?DISTRIBUCI[OÓ]N\s+POBLACI[OÓ]N[\s\S]*|\bGR[AÁ]FICO\s+N[\?°º]?\s*\d+\b[\s\S]*)$",
            "",
            t,
        ).strip()
    if not re.search(r"\d", t):
        return t.strip()

    # Cortamos bloques presupuestarios densos tipo "Al mes $ m/n ... Inciso ... Item ... Total"
    if "m/n" in t or "Al me" in t or "Inciso" in t or "INCISO" in t:
        t = re.sub(
            r"(?:Al\s+me[s8]\s+En\s+\d+\s+meses|Inciso\s+\d+\s+[\s\S]{0,80}?\$?\s*m/n[\.\s]+)[\s\S]*?(?=(?:\bSr[\.,]\s+[A-ZÁÉÍÓÚÑ]|\.\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,}\s+[a-záéíóúñ]{3,}\s+[a-záéíóúñ]{3,}|$))",
            " ",
            t,
            flags=re.IGNORECASE,
        )
    # Eliminamos secuencias largas de cifras / planillas contables ('600.— — 100.—')
    t = re.sub(
        r"(?:\b[\$\£]?\d{1,3}(?:[\.,]\d{3})*(?:,\d{1,2})?\.?[—\-]*\s+){6,}[\$\£]?\d[\d\.,—\-\)\(]*",
        " ",
        t,
    )
    # Limpiamos líneas de puntos suspensivos de índices/tablas (. . . . .)
    if ". ." in t:
        t = re.sub(r"(?:\.\s*){5,}", " ", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def es_puro_indice_o_anexo(texto: str) -> bool:
    """Detecta si un texto restante pertenece por completo a un índice, nomenclátor o anexo."""
    if not texto:
        return True
    s = texto.strip()
    letras = re.sub(r"[^A-Za-zÁÉÍÓÚÑáéíóúñ]", "", s)
    if len(letras) < 2:
        return True
    if len(re.findall(r"V[eé]ase\s+(?!p[aá]gs?\.?\b)[A-ZÁÉÍÓÚÑ][^\.]+,\s*(?:[IVX]+|\d+)", s)) >= 2:
        return True
    if re.search(r"^(?:NOMENCL[AÁ]TOR|LEYES\s+SANCIONADAS|[IÍ]NDICE\s+(?:GENERAL|ALFAB[EÉ]TICO)|ASUNTOS\s+ENTRADOS)\b", s):
        return True
    if re.search(r"Proyecto\s+de\s+ley\s*\(subscripto\)", s, re.IGNORECASE) and not re.search(
        r"\b(señor\s+presidente|honorable\s+cámara|pido\s+la\s+palabra)\b", s, re.IGNORECASE
    ):
        return True
    # Guardia anti-falsos positivos: si los primeros 220 caracteres contienen prosa discursiva real, conservar
    inicio_220 = s[:220]
    tiene_prosa_inicial = bool(
        re.search(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,}(?:\s+[a-záéíóúñ]{2,}){2,}", inicio_220)
        and re.search(r"\b(señor|presidente|diputado|senador|ley|país|asunto|intervenci[oó]n|importante|pueblo|debe|digo|pido|creo|entiendo|proyecto|gobierno)\b", inicio_220, re.I)
    )
    if tiene_prosa_inicial:
        return False
    pals = s.split()
    if len(pals) >= 10:
        nums = sum(1 for p in pals if re.fullmatch(r"[\$\£]?[\d\.,\-%—]+", p))
        if nums / len(pals) > 0.52 and not re.search(r"\b(señor|presidente|diputado|senador|ley|país)\b", s, re.IGNORECASE):
            return True
    return False


def limpiar_etapa_a(texto: str, orador: str = "") -> Tuple[str, List[str]]:
    """
    Aplica cirugía estructural determinística (Etapa A).
    Retorna `(texto_limpio, etiquetas_aplicadas)`.
    """
    tags: List[str] = []
    if not texto:
        return "", ["VACIO"]

    t = str(texto).replace("\x00", " ").strip()

    # Eliminamos cornisas pegadas a guiones antes que todo para preservar la palabra partida y evitar falsos positivos
    t_corn_g = REGEX_CORNISA_CON_GUION.sub(r"\1 ", t)
    if t_corn_g != t:
        t = t_corn_g
        tags.append("CORNISA_GUION")
    t = REGEX_NOTA_PIE.sub(" ", t)

    # 1. Preámbulo de NOMENCLÁTOR / ÍNDICE al inicio (ej. ID=16345; nunca confundir notas al pie 'Véase pág.')
    head = t[:600]
    if (
        re.search(r"\b(?:NOMENCL[AÁ]TOR(?:\s+(?:GENERAL|DE))?|[IÍ]NDICE\s+(?:GENERAL|ALFAB[EÉ]TICO))\b", head)
        or len(re.findall(r"Proyecto\s+de\s+ley\.?\s*\(subscripto\)", head, re.I)) >= 1
        or len(re.findall(r"\bV[eé]ase\s+(?!p[aá]gs?\.?\b)[A-ZÁÉÍÓÚÑ][^\.]+,\s*(?:[IVX]+|\d+)", head)) >= 2
    ):
        if "NO IDENTIFICADO" in (orador or "").upper() and len(t) > 50000:
            return "", ["ELIMINAR_INDICE_GIGANTE"]
        return "", ["ELIMINAR_INDICE"]

    # 2. Cortes tras el discurso / apéndices tragados
    m_ap = REGEX_APENDICE_FINAL.search(t)
    if m_ap:
        t = t[: m_ap.start()].strip()
        tags.append("CORTE_APENDICE")

    # Resguardo adicional para el cierre formal de LEYES SANCIONADAS ("Dada en la Sala de Sesiones del Congreso/Senado Argentino")
    m_dada = re.search(r"\bDada?\s+en\s+la\s+Sala\s+de\s+Sesiones\s+del\s+(?:Congreso|Senado)\s+Argentino\b", t)
    if m_dada and (len(t) > 5000 or m_dada.start() > 1500):
        t = t[: m_dada.start()].strip()
        tags.append("CORTE_DADA_SALA")

    # Resguardo si tras "proyecto sancionado por el Senado." arranca texto de LEYES SANCIONADAS ("Enero 26 de 1939 60' 60». — LEY ...")
    if len(t) > 8000:
        m_ley_ap = re.search(
            r"(proyecto\s+sancionado\s+por\s+el\s+Senado\.)\s*(?:Enero|Febrero|Marzo|Abril|Mayo|Junio|Julio|Agosto|Septiembre|Octubre|Noviembre|Diciembre)\s+\d{1,2}\s+de\s+19[23]\d(?:\s*\d+['º°»\.\s—\-]+){1,4}LEY\b",
            t,
        )
        if m_ley_ap:
            t = t[: m_ley_ap.end(1)].strip()
            tags.append("CORTE_LEY_FIN_TOMO")

    # Resguardo para listados de leyes al cierre de tomo (ej. '12.155 ... 12.161 Régimen...')
    if len(t) > 5000:
        m_list_leyes = re.search(r"(?:\b1[12]\.\d{3}\s*[—\-]?\s*[A-ZÁÉÍÓÚÑ][^\.]{8,110}\.\s*){3,}$", t)
        if m_list_leyes:
            t = t[: m_list_leyes.start()].strip()
            tags.append("CORTE_LISTA_LEYES")

    m_lev = re.search(r"\b(Queda\s+levantada\s+la\s+(?:sesi[oó]n|reuni[oó]n|84B))\b", t, re.I)
    if m_lev and len(t) - m_lev.end() > 4000 and re.search(r"(?:Senado\s+y\s+C[aá]mara|Art[ií]culo\s+1|Dada\s+en\s+la\s+Sala)", t[m_lev.end() :], re.I):
        t = t[: m_lev.end()].strip()
        tags.append("CORTE_TRAS_LEVANTADA")

    m_hora = REGEX_ERA_LA_HORA.search(t)
    if m_hora:
        t = t[: m_hora.start()].strip()
        tags.append("CORTE_ERA_HORA")

    m_prox = REGEX_ENCABEZADO_PROXIMA_SESION.search(t)
    if m_prox and len(t[: m_prox.start()].strip()) >= 10:
        t = t[: m_prox.start()].strip()
        tags.append("CORTE_PROXIMA_SESION")

    m_ci = REGEX_CUARTO_INTERMEDIO_ANEXO.search(t)
    if m_ci:
        t = t[: m_ci.end(1)].strip()
        tags.append("CORTE_CUARTO_INTERMEDIO")

    m_proc = REGEX_TRAS_PROCEDIMIENTO_MESA.search(t)
    if m_proc:
        t = t[: m_proc.end(1)].strip()
        tags.append("CORTE_TRAS_PROCEDIMIENTO")

    # 3. Bloques embebidos no discursivos (guardados con chequeo literal rápido)
    t2 = t
    if "PRESENTES" in t2:
        t2 = REGEX_LISTA_PRESENTES.sub(" ", t2)
    if "SUMARIO" in t2:
        t2 = REGEX_BLOQUE_SUMARIO.sub(" ", t2)
    if (
        "CONGRESO" in t2
        or "GONGRESO" in t2
        or "MARA" in t2
        or "CAMABA" in t2
        or "Reuni" in t2
        or "Beimión" in t2
        or "DIARIO DE SESIONES" in t2
    ):
        t2 = REGEX_CORNISA_INTERNA.sub(" ", t2)
    if t2 != t:
        tags.append("CORNISA_O_PIE")
    t = t2

    # 4. Lecturas formales de proyectos, despachos y textos leídos
    if "Se lee:" in t or "(Leyendo):" in t:
        t_new = REGEX_LECTURA_SE_LEE.sub(" ", t)
        if t_new != t:
            tags.append("LECTURA_SE_LEE")
            t = t_new
    if "PROYECTO DE " in t:
        t_new = REGEX_PROYECTO_FORMAL.sub(" ", t)
        if t_new != t:
            tags.append("PROYECTO_FORMAL")
            t = t_new
    if "Vuestra Comisión" in t or "Vuestra Comision" in t:
        t_new = REGEX_DESPACHO_COMISION.sub(" ", t)
        if t_new != t:
            tags.append("DESPACHO_COMISION")
            t = t_new
    if "Honorable Congreso" in t:
        t_new = REGEX_ESCRITO_FUNDAMENTOS.sub(" ", t)
        if t_new != t:
            tags.append("ESCRITO_FUND")
            t = t_new

    # 5. Títulos sueltos en mayúsculas y tablas presupuestarias
    t_tit = REGEX_TITULO_MAYUS_AISLADO.sub(" ", t)
    if t_tit != t:
        tags.append("TITULO_MAYUS")
        t = t_tit

    t_tab = detectar_tabla_en_segmento(t)
    if t_tab != t:
        tags.append("TABLA_NUM")
        t = t_tab

    # 6. Fugas de otro orador dentro del texto
    if REGEX_PREFIJO_ORADOR.match(t):
        t = REGEX_PREFIJO_ORADOR.sub("", t).strip()
        tags.append("PREFIJO_ORADOR")

    m_bleed = REGEX_FUGA_ORADOR_INTERNA.search(t)
    if m_bleed:
        # Cortamos solo si ya había al menos una frase sustantiva antes de la fuga
        antes = t[: m_bleed.start()].strip()
        if len(antes) >= 8:
            t = antes
            tags.append("FUGA_ORADOR_FIN")

    t = re.sub(r"\s{2,}", " ", t).strip()
    if es_puro_indice_o_anexo(t):
        return "", tags + ["ELIMINAR_ANEXO"]
    return t, tags


# ---------------------------------------------------------------------------
# Etapa B: Reconstrucción selectiva 4 columnas desde PDFs fuente
# ---------------------------------------------------------------------------
def indexar_pdfs_disponibles() -> Dict[str, Path]:
    """Mapea nombre_pdf -> ruta, priorizando el workspace local y luego G:\\Mi unidad\\Fuentes."""
    mapa: Dict[str, Path] = {}
    for p in ROOT_DIR.glob("*.pdf"):
        mapa[p.name] = p
    if RUTA_DRIVE_FUENTES.exists():
        for p in RUTA_DRIVE_FUENTES.rglob("*.pdf"):
            mapa.setdefault(p.name, p)
    return mapa


def necesita_reconstruccion_pdf(texto_orig: str, texto_a: str, tags_a: List[str]) -> bool:
    """Identifica filas con mezcla de columnas o cortes abruptos reconstruibles desde el PDF."""
    if not texto_a:
        return False
    if "PREFIJO_ORADOR" in tags_a:
        return True
    # Evaluamos sobre texto_a ya sin apéndices para no reescribir cierres limpios
    if re.search(r"\s[»«\[]\s+[a-záéíóúñ]", texto_a):
        return True
    if re.search(r"afirmaci[oó]n\s+que\s+sucediendo|llevar\s+a\s+la\s+Presidencia\s*[\[\s]+sentativo", texto_a):
        return True
    return False


def buscar_mejor_match_pdf(
    texto_db: str,
    orador_db: str,
    intervenciones_pdf: List[Dict],
) -> Optional[str]:
    """Busca el turno equivalente dentro de la ventana 4-col extraída del PDF."""
    if not intervenciones_pdf or not texto_db:
        return None

    ap_orador = (orador_db or "").split(",")[0].strip().lower()
    pals_db = [p for p in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}", texto_db)]
    ancla_ini = " ".join(pals_db[:6]).lower()
    ancla_fin = " ".join(pals_db[-6:]).lower() if len(pals_db) >= 8 else ""

    mejor_score = 0.0
    mejor_txt: Optional[str] = None
    for item in intervenciones_pdf:
        orad_pdf = (item.get("orador") or "").lower()
        t_pdf = item.get("texto") or ""
        if len(t_pdf) < 15:
            continue
        if ap_orador and "no identificado" not in ap_orador and ap_orador not in orad_pdf:
            if fuzz.ratio(ap_orador, orad_pdf) < 62:
                continue

        s_ini = fuzz.partial_ratio(ancla_ini, t_pdf[: min(len(t_pdf), 450)].lower()) if ancla_ini else 0
        s_fin = fuzz.partial_ratio(ancla_fin, t_pdf[-min(len(t_pdf), 450) :].lower()) if ancla_fin else s_ini
        s_glob = fuzz.token_set_ratio(texto_db[:600].lower(), t_pdf[:600].lower())
        if s_ini >= 84.0:
            score = max(80.0, 0.50 * s_ini + 0.20 * s_fin + 0.30 * s_glob)
        else:
            score = 0.45 * s_ini + 0.25 * s_fin + 0.30 * s_glob
        if score > mejor_score:
            mejor_score = score
            mejor_txt = t_pdf

    if mejor_score >= 74.0 and mejor_txt:
        return mejor_txt
    return None


def ejecutar_etapa_b_pdf(
    df: pd.DataFrame,
    textos_a: List[str],
    tags_lista: List[List[str]],
    solo_pdfs_locales: bool = False,
) -> Tuple[List[str], int]:
    """Reconstruye intervenciones dañadas por columnas mezcladas usando los PDFs fuente."""
    from extractores.extractor_intervenciones import (
        extraer_paginas_4col_pdf,
        parsear_sesiones_e_intervenciones,
    )

    mapa_pdfs = indexar_pdfs_disponibles()
    locales = {p.name for p in ROOT_DIR.glob("*.pdf")}

    por_archivo: Dict[str, List[int]] = {}
    for idx in range(len(df)):
        t_a = textos_a[idx]
        t_o = str(df.iloc[idx]["texto_canonico"] or "")
        if necesita_reconstruccion_pdf(t_o, t_a, tags_lista[idx]):
            arch = str(df.iloc[idx]["archivo_sesion"] or "")
            if not arch or arch not in mapa_pdfs:
                continue
            if solo_pdfs_locales and arch not in locales:
                continue
            por_archivo.setdefault(arch, []).append(idx)

    resultado = list(textos_a)
    reconstruidas = 0
    drive_stalls = 0
    t_b0 = time.monotonic()

    print(f"[Etapa B] PDFs con filas candidatas a reconstrucción 4-col: {len(por_archivo)} archivos")

    # Procesamos primero los PDFs locales en workspace, luego los del Drive
    orden_archs = sorted(por_archivo.keys(), key=lambda a: (0 if a in locales else 1, a))
    executor = ThreadPoolExecutor(max_workers=1)

    try:
        for arch in orden_archs:
            if (time.monotonic() - t_b0) > 150.0 and arch not in locales:
                print(f"[Etapa B] Tope temporal de Drive alcanzado tras {reconstruidas} reconstrucciones.")
                break

            idxs_fila = por_archivo[arch]
            ruta_pdf = mapa_pdfs[arch]
            camara = "Senadores" if (arch.upper().startswith("CS") or arch.upper().startswith("DSS")) else "Diputados"
            m_anio = re.search(r"(19[23]\d)", arch)
            anio = m_anio.group(1) if m_anio else "1930"

            pags_db = [int(df.iloc[i]["nro_pagina"] or 1) for i in idxs_fila]
            # Ventana inteligente: si nro_pagina == 1 arrancamos desde p.18..60 (por preliminares), sino p-6..p+14
            rangos: List[Tuple[int, int]] = []
            for p in pags_db:
                if p <= 2:
                    rangos.append((18, 60))
                else:
                    rangos.append((max(1, p - 6), p + 16))
            # Fusionamos rangos solapados para leer cada página una única vez
            rangos.sort()
            fusionados: List[Tuple[int, int]] = []
            for a, b in rangos:
                if not fusionados or a > fusionados[-1][1] + 5:
                    fusionados.append([a, b])  # type: ignore
                else:
                    fusionados[-1][1] = max(fusionados[-1][1], b)

            def _leer_ventanas():
                todas_pags = []
                for pa, pb in fusionados:
                    todas_pags.extend(extraer_paginas_4col_pdf(ruta_pdf, pa, pb))
                return todas_pags

            try:
                fut = executor.submit(_leer_ventanas)
                pags_pdf = fut.result(timeout=25.0)
            except FuturesTimeoutError:
                drive_stalls += 1
                print(f"   [!] Timeout (>25s) leyendo {arch} en Drive. Omitido.")
                if drive_stalls >= 5:
                    print("   [!] Múltiples demoras en Drive; cerrando Etapa B remota.")
                    break
                continue
            except Exception as e:
                print(f"   [!] Error leyendo {arch}: {e}")
                continue

            if not pags_pdf:
                continue

            ses_pdf = parsear_sesiones_e_intervenciones(pags_pdf, arch, camara, anio)
            inters_pdf = [it for s in ses_pdf for it in s["intervenciones"]]
            if not inters_pdf:
                continue

            for idx in idxs_fila:
                t_a = resultado[idx]
                t_orig_i = str(df.iloc[idx]["texto_canonico"] or "")
                orador = str(df.iloc[idx]["nombre_parl"] or "")
                cand = buscar_mejor_match_pdf(t_a, orador, inters_pdf)
                if not cand:
                    continue
                cand_limpio, _ = limpiar_etapa_a(cand, orador)
                if not cand_limpio:
                    continue
                tiene_corte_col = bool(
                    re.search(
                        r"\s[»«\[]\s+[a-záéíóúñ]|afirmaci[oó]n\s+que\s+sucediendo|llevar\s+a\s+la\s+Presidencia\s*\[",
                        t_orig_i,
                    )
                )
                # Aceptamos si reconstruye texto roto aunque sea más corto (quitó columna ajena pegada)
                min_len_factor = 0.20 if (tiene_corte_col or "PREFIJO_ORADOR" in tags_lista[idx]) else 0.72
                if len(cand_limpio) >= max(25, len(t_a) * min_len_factor) and len(cand_limpio) <= max(len(t_a) * 2.8, 800):
                    resultado[idx] = cand_limpio
                    reconstruidas += 1
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return resultado, reconstruidas


# ---------------------------------------------------------------------------
# Etapa C: Lista blanca 1929–1939 + reparación determinística de OCR
# ---------------------------------------------------------------------------
def construir_diccionario_y_whitelist(df: pd.DataFrame) -> Tuple[SpellChecker, Set[str]]:
    """Arma el diccionario español enriquecido con apellidos históricos, provincias e instituciones 1930."""
    spell = SpellChecker(language="es")
    whitelist: Set[str] = {
        "honorabilidad", "quorum", "taquígrafos", "taquígrafo", "taquigráfica",
        "frigorífico", "frigoríficos", "avalúo", "avalúos", "redescuento",
        "librecambio", "librecambismo", "librecambista", "proteccionismo",
        "empréstito", "empréstitos", "conversion", "conversión", "arancelario",
        "arancelaria", "monopolista", "trust", "trusts", "latifundio",
        "exportador", "exportadora", "importador", "importadora", "ferrocarril",
        "ferrocarriles", "ferroviario", "ferroviaria", "yacimiento", "yacimientos",
        "petrolíferos", "ypf", "roca", "runciman", "pinedo", "dickmann", "repetto",
        "irazusta", "lisandro", "saavedra", "lamas", "alberdi", "sarmiento",
        "avellaneda", "irigoyen", "yrigoyen", "alvear", "justo", "ortiz", "castillo",
        "bunge", "noble", "ugarte", "fresco", "laurencena", "patrón", "costas",
        "fué", "dió", "vió", "éste", "ésta", "éstos", "éstas", "éso", "ésa", "sólo",
        "antipersonalista", "antipersonalistas", "concordancia", "demoprogresista",
        "uía", "cgt", "junta", "reguladora", "autarquía", "autárquico", "subvención",
        "inciso", "incisos", "ítem", "partida", "partidas", "presupuestario",
        "constitucionalidad", "inconstitucionalidad", "interpelación", "despacho",
        "prosecretario", "prosecretaría", "presidencia", "vicepresidencia",
        "subsecretario", "minuta", "apoyado", "aplausos", "risas", "murmullos",
        "vuestra", "excelentísimo", "moneda", "oro", "libras", "esterlinas",
        "pesos", "centavos", "cuota", "cuotas", "contingente", "contingentes",
        "chilled", "beef", "shillings", "dumping", "clearing", "swap",
        "tucumán", "córdoba", "mendoza", "santa", "fe", "corrientes", "salta",
        "jujuy", "catamarca", "rioja", "santiago", "estero", "san", "luis", "juan",
        "patagonia", "chaco", "formosa", "misiones", "neuquén", "chubut", "pampa",
        "argentina", "argentino", "argentinos", "argentinas", "nación", "congreso",
    }

    for col in ("nombre_parl", "provincia", "partido_limpio"):
        if col in df.columns:
            for val in df[col].dropna().unique():
                for tok in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}", str(val)):
                    whitelist.add(tok.lower())

    return spell, whitelist


PALABRAS_CORPUS_SIEMPRE_ERRATAS = {
    "qup", "lcy", "lcyes", "ele", "cl", "pata", "soñor", "sofior", "señol",
    "soñores", "sofiores", "cánara", "genoral", "añrmativa", "númoro", "dipntado",
    "proyecio", "gobicrno", "prcsidente", "nacionai", "repúbiica", "apellas", "deibe",
    "sbbre", "asnnto", "liora", "extramas", "ksión", "oficia", "studips",
    "guülot", "emparanza", "pigueroa", "fígueroa", "borno", "do", "tin", "puos",
    "que\"", "qUe", "deJ", "isr", "anb", "hls", "ojs", "imi",
}

EXCEPCIONES_CONSONANTES_VALIDAS = re.compile(r"(?:nstr|bstr|nscr|bscr|nsgr|dscr|xtr)")


def enriquecer_vocabulario_desde_corpus(
    textos: List[str], spell: SpellChecker, whitelist: Set[str]
) -> Set[str]:
    """
    Amplía el vocabulario español con palabras limpias frecuentes del corpus parlamentario
    (incluyendo conjugaciones, enclíticos, prefijos `kilo`/`warr` y grupos `nstr`/`bscr`/`nscr`)
    sin validar errores recurrentes de OCR.
    """
    freq_palabras: Counter = Counter()
    for t in textos:
        if not t:
            continue
        for tok in set(re.findall(r"\b[a-záéíóúñü]{2,}\b", t)):
            freq_palabras[tok] += 1

    vocab_valido = set(whitelist)
    for tok, cnt in freq_palabras.items():
        if cnt < 6:
            continue
        if tok in PALABRAS_CORPUS_SIEMPRE_ERRATAS:
            continue
        if re.fullmatch(r"[ivxlcdm]{2,7}", tok):
            vocab_valido.add(tok)
            continue
        # Descartamos secuencias fonotácticas imposibles, pero permitimos grupos españoles válidos (construir, inscriptos, kilos, etc.)
        tok_test = EXCEPCIONES_CONSONANTES_VALIDAS.sub("tr", tok)
        if re.search(r"(?:[bcdfghjklmnpqrstvwxyz]{4,}|ñ[bcdfghjklmnpqrstvwxyz]|f[bcdfghjkmnñpqstvwxyz])", tok_test):
            continue
        vocab_valido.add(tok)

    spell.word_frequency.load_words(list(vocab_valido))
    return vocab_valido


SUSTITUCIONES_OCR_1930 = [
    (re.compile(r"\b(?:Soñor|Sofior|Señol)\b"), "Señor"),
    (re.compile(r"\b(?:soñor|sofior)\b"), "señor"),
    (re.compile(r"\b(?:Soñores|Sofiores)\b"), "Señores"),
    (re.compile(r"\b(?:soñores|sofiores)\b"), "señores"),
    (re.compile(r"\bC[áa]nara\b"), "Cámara"),
    (re.compile(r"\bc[áa]nara\b"), "cámara"),
    (re.compile(r"\bGenoral\b"), "General"),
    (re.compile(r"\bgenoral\b"), "general"),
    (re.compile(r"\bañrmativa\b"), "afirmativa"),
    (re.compile(r"\bañrmaci[oó]n\b"), "afirmación"),
    (re.compile(r"\bnúmoro\b"), "número"),
    (re.compile(r"\bdipntado\b"), "diputado"),
    (re.compile(r"\bDipntado\b"), "Diputado"),
    (re.compile(r"\bpaTa\b"), "para"),
    (re.compile(r"\blcy\b"), "ley"),
    (re.compile(r"\blcyes\b"), "leyes"),
    (re.compile(r"\b(?:quo|qup|qUe)\b"), "que"),
    (re.compile(r"\bpuos\b"), "pues"),
    (re.compile(r"\bdeJ\b"), "del"),
    (re.compile(r"\bISr(?=[\.,]\s+)"), "Sr"),
    (re.compile(r"\bproyecio\b"), "proyecto"),
    (re.compile(r"\bgobicrno\b"), "gobierno"),
    (re.compile(r"\bprcsidente\b"), "presidente"),
    (re.compile(r"\bPrcsidente\b"), "Presidente"),
    (re.compile(r"\bnacionaI\b"), "nacional"),
    (re.compile(r"\bNacionaI\b"), "Nacional"),
    (re.compile(r"\brep[uú]bIica\b"), "república"),
    (re.compile(r"\bRep[uú]bIica\b"), "República"),
    (re.compile(r"\barohivo\b"), "archivo"),
    (re.compile(r"\bmorcados\b"), "mercados"),
    (re.compile(r"\bdebatos\b"), "debates"),
    (re.compile(r"\bntereses\b"), "intereses"),
    (re.compile(r"\bhecíio\b"), "hecho"),
    (re.compile(r"\bnostros\b"), "nosotros"),
    (re.compile(r"\boficia(?=\.\.\.|[\.,;:\s]|$)"), "oficial"),
    (re.compile(r"\bnna\b"), "una"),
    (re.compile(r"\bma yor\b"), "mayor"),
    (re.compile(r"\bDiccioi nario\b"), "Diccionario"),
    (re.compile(r"\befi- cíente\b"), "eficiente"),
    (re.compile(r"en ¿1 mundo"), "en el mundo"),
    (re.compile(r"sesión do hoy"), "sesión de hoy"),
    (re.compile(r"\bdo\s+(la|el|los|las|un|una|unos|unas|su|sus|este|esta|ese|esa|nuestro|nuestra)\b"), r"de \1"),
    (re.compile(r"\bele\s+(la|el|los|las|su|sus|gastos|ley|leyes|este|esta|acuerdo)\b"), r"de \1"),
    (re.compile(r"\bcl\s+(proyecto|país|señor|gobierno|Estado|Congreso|debate|artículo|presupuesto|banco|régimen|comercio)\b"), r"el \1"),
    (re.compile(r"\bTin\s+(reportaje|proyecto|asunto|diputado|senador|informe|decreto|caso|problema|sistema)\b"), r"un \1"),
    (re.compile(r"\b(artículo|inciso|título|capítulo)\s+l[°º9]\b", re.IGNORECASE), r"\1 1º"),
]


PREFIJOS_COMPUESTOS_CONSERVAR = {
    "ex", "pre", "sub", "anti", "co", "re", "semi", "inter", "socio", "político",
    "politico", "económico", "economico", "anglo", "franco", "hispano", "argentino",
    "ítalo", "italo", "norte", "sud", "sur", "vice", "pro", "post", "pos", "super",
    "supra", "ultra", "extra", "intra", "trans", "tras", "auto", "bio", "geo",
    "hidro", "termo", "electro", "radio", "tele", "micro", "macro", "multi", "pluri",
    "poli", "mono", "uni", "bi", "tri", "cuasi", "pseudo", "neo", "paleo", "pan",
    "físico", "fisico", "químico", "quimico", "técnico", "tecnico", "social", "cívico",
    "civico", "histórico", "historico", "jurídico", "juridico",
}


def reparar_guiones_partidos(texto: str, spell: SpellChecker, whitelist: Set[str]) -> str:
    """Une palabras partidas por guion al cruzar fin de línea o limpia guiones sueltos tras palabra completa."""
    if "-" not in texto:
        return texto

    def _reemp(m: re.Match) -> str:
        izq, der = m.group(1), m.group(2)
        cand = izq + der
        cand_low = cand.lower()
        if len(cand) >= 4 and (cand_low in whitelist or cand_low in spell):
            return cand
        izq_low = izq.lower()
        if len(izq) >= 3 and izq_low not in PREFIJOS_COMPUESTOS_CONSERVAR and (izq_low in whitelist or izq_low in spell):
            return f"{izq} {der}"
        return m.group(0)

    return re.sub(r"\b([A-Za-zÁÉÍÓÚÑáéíóúñ]{2,})-\s+([a-záéíóúñ]{2,})\b", _reemp, texto)


def limpiar_etapa_c(texto: str, spell: SpellChecker, whitelist: Set[str]) -> str:
    """Reparación determinística de símbolos OCR, puntuación pegada y erratas típicas de 1930."""
    if not texto:
        return ""

    t = texto
    # Eliminamos símbolos basura de escáner que nunca aparecen en discursos parlamentarios
    t = re.sub(r"[\^\*•~¬\\\|]+", " ", t)

    # Reparar OCR típico de ']' usado por 'l' (' ]a ' -> ' la ', ' ]o ' -> ' lo ', etc.) antes de barrer corchetes
    t = re.sub(r"([a-záéíóúñA-ZÁÉÍÓÚÑ])\^([a-záéíóúñA-ZÁÉÍÓÚÑ])", r"\1\2", t)
    t = re.sub(r"\](a|o|e|os|as|es)\b", r"l\1", t)
    # Quitar corchetes OCR huérfanos conservando eventuales acotaciones válidas entre corchetes
    if "[" in t or "]" in t:
        t = re.sub(
            r"\[\s*(sic|aplausos|risas|murmullos|interrupci[oó]n|\.{3}|\d{1,3})\s*\]",
            lambda m: f"\x01B0{m.group(1)}\x01B1",
            t,
            flags=re.IGNORECASE,
        )
        t = t.replace("[", "").replace("]", "")
        t = t.replace("\x01B0", "[").replace("\x01B1", "]")
    # Limpiamos comillas angulares huérfanas ('» ' sin '«' previo)
    if t.count("«") != t.count("»"):
        t = re.sub(r"\s+[»«]\s+", " ", t)
        t = re.sub(r"^[»«]\s+", "", t)

    # Unir palabras cortadas con guion
    t = reparar_guiones_partidos(t, spell, whitelist)

    # Espacios antes de puntuación
    t = re.sub(r"\s+([,;:.?!])", r"\1", t)
    # Puntos o comas pegados dentro de palabras (protegiendo abreviaturas como Sr., Dr., S.A., m/n.)
    t = re.sub(r"\b([a-záéíóúñ]{2,})\.([a-záéíóúñ]{2,})\b", r"\1. \2", t)
    t = re.sub(
        r"\b(Es|Que|De|En|El|La|Los|Las|Por|Con|Para|No|Si|Sí|Un|Una|Se|Al|Del|Mi|Su|Ya|Hay|Pero|Como)\.([a-záéíóúñ]{2,})\b",
        r"\1 \2",
        t,
    )
    t = re.sub(
        r"\b(?!(?:Sr|Sra|Dr|Dra|Art|N[úu]m|Inc|Cap|P[áa]g|Vol|Obs|C[íi]a|Exp|Rep|Dip|Sen|Min|Sec|Gral|Cnel|Tte|Ing|Prof|Bs|Sta|Sto|Av)\.)([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,18})\.([a-záéíóúñ]{2,})\b",
        r"\1. \2",
        t,
    )
    t = re.sub(r"\b([a-záéíóúñ]{2,}),([a-záéíóúñ]{2,})\b", r"\1, \2", t)
    # Punto indebido del OCR tras palabra funcional seguido de palabra en minúscula ('qué. probabilidades' -> 'qué probabilidades')
    t = re.sub(
        r"\b(qué|que|de|del|el|la|los|las|un|una|en|por|con|para|se|su|sus|mi|al)\.\s+([a-záéíóúñ]{3,})\b",
        r"\1 \2",
        t,
    )

    for rx, rep in SUSTITUCIONES_OCR_1930:
        t = rx.sub(rep, t)

    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


# ---------------------------------------------------------------------------
# Evaluador de anomalías para priorizar la cola de Etapa D (Groq / Qwen)
# ---------------------------------------------------------------------------
def evaluar_anomalia_fila(texto: str, spell: SpellChecker, whitelist: Set[str]) -> Tuple[int, List[str]]:
    """
    Puntúa una intervención limpia tras Etapas A-C.
    Retorna `(nivel_severidad, motivos)` donde:
      - 2 = Alta (errores severos OCR, >=2 palabras desconocidas/corruptas, fugas residuales).
      - 1 = Moderada (1 palabra dudosa, puntuación anómala o sospecha leve).
      - 0 = Limpia (sin anomalías detectables; no gasta tokens en Qwen).
    """
    if not texto:
        return 0, []

    motivos: List[str] = []
    if re.search(r"[\^\*•~¬\|\\\[\]]", texto):
        motivos.append("simbolo_ocr")
    if re.search(r"\b(CONGRESO NACIONAL|LEYES SANCIONADAS|NOMENCL[AÁ]TOR|INSERCI[OÓ]N SOLICITADA|ASUNTOS ENTRADOS|Vuestra Comisi[oó]n|—Se lee:)\b", texto):
        motivos.append("bloque_residual")
    if re.search(r"\b[a-záéíóúñ]{2,}-\s+[a-záéíóúñ]{2,}\b", texto):
        motivos.append("guion_partido")
    if re.search(r"\b[A-Za-zÁÉÍÓÚÑáéíóúñ]+[\.,][a-záéíóúñ]+\b", texto):
        motivos.append("puntuacion_pegada")
    if re.search(r"[»«]\s+[a-záéíóúñ]", texto):
        motivos.append("corte_columna")

    tokens = re.findall(r"\b[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}\b", texto)
    # No contamos nombres propios capitalizados en mitad de oración si hay pocos,
    # pero sí letras mezcladas (mayúscula dentro de minúscula: 'aB', 'pOr', 'I') o palabras desconocidas
    raras = []
    for i, tok in enumerate(tokens):
        if re.search(r"[a-záéíóúñ][A-ZÁÉÍÓÚÑ]|[A-ZÁÉÍÓÚÑ]{2,}[a-záéíóúñ]", tok):
            raras.append(tok)
            continue
        low = tok.lower()
        if low in whitelist or low in spell or re.fullmatch(r"[ivxlcdm]{2,7}", low):
            continue
        # Ignoramos nombres propios en mayúscula inicial salvo que tengan caracteres extraños
        if tok[0].isupper() and len(tok) >= 4:
            continue
        raras.append(tok)

    n_tok = max(len(tokens), 1)
    ratio_raras = len(raras) / n_tok

    # Nivel 2 (Alta): concentración real de errores de OCR, símbolos/cortes o bloques residuales (evitando falsos positivos en discursos largos limpios)
    if (
        (len(raras) >= 3 and ratio_raras >= 0.04)
        or len(raras) >= 12
        or ratio_raras >= 0.14
        or "corte_columna" in motivos
        or "bloque_residual" in motivos
        or "guion_partido" in motivos
        or "simbolo_ocr" in motivos
    ):
        return 2, motivos + [f"oov={len(raras)}/{len(tokens)}"]
    if len(raras) >= 1 or motivos:
        return 1, motivos + [f"oov={len(raras)}"]
    return 0, []


# ---------------------------------------------------------------------------
# Fase --preparar (Etapas A + B + C)
# ---------------------------------------------------------------------------
def ejecutar_preparar(solo_pdfs_locales: bool = False) -> None:
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    if not CACHE_PATH.exists():
        raise FileNotFoundError(f"No existe el espejo local: {CACHE_PATH}")

    print(f"[*] Cargando espejo de `intervenciones`: {CACHE_PATH}")
    df = pd.read_pickle(CACHE_PATH)
    print(f"    Total filas cargadas: {len(df):,}")

    if not BACKUP_PATH.exists():
        print(f"[*] Guardando respaldo inmutable pre-curación en {BACKUP_PATH}...")
        df[["id_intervencion", "id_sesion", "nro_pagina", "nombre_parl", "archivo_sesion", "texto_canonico"]].to_pickle(BACKUP_PATH)

    # Etapa A
    print("\n[Etapa A] Ejecutando cirugía estructural sobre 64.636 filas...")
    textos_a: List[str] = []
    tags_a: List[List[str]] = []
    for _, row in df.iterrows():
        t_clean, tags = limpiar_etapa_a(row["texto_canonico"], str(row.get("nombre_parl") or ""))
        textos_a.append(t_clean)
        tags_a.append(tags)

    eliminadas_a = sum(1 for t in textos_a if not t)
    print(f"    Candidatas a eliminación tras Etapa A: {eliminadas_a:,} filas")

    # Guardrail del plan: inspeccionar eliminaciones antes de seguir
    df_tmp_del = df.copy()
    df_tmp_del["t_a"] = textos_a
    df_tmp_del["tags_a"] = tags_a
    del_df = df_tmp_del[df_tmp_del["t_a"] == ""]
    big_del = del_df[del_df["texto_canonico"].fillna("").str.len() > 500]
    print(f"    De las eliminadas, tienen >500 chars originales: {len(big_del)}")
    print("    --- Muestra aleatoria de 15 eliminaciones (<500 chars) ---")
    short_del = del_df[del_df["texto_canonico"].fillna("").str.len() <= 500]
    for _, r in short_del.sample(n=min(15, len(short_del)), random_state=42).iterrows():
        print(f"      ID={r['id_intervencion']} ({r['nombre_parl']}) tags={r['tags_a']}: {repr(str(r['texto_canonico'])[:120])}")
    print("    --- Muestra de 15 eliminaciones (>500 chars) ---")
    for _, r in big_del.head(15).iterrows():
        print(f"      ID={r['id_intervencion']} ({r['nombre_parl']}) len={len(str(r['texto_canonico']))} tags={r['tags_a']}: {repr(str(r['texto_canonico'])[:120])}")

    if eliminadas_a > 3500:
        raise RuntimeError(
            f"GUARDRAIL ACTIVADO: {eliminadas_a} filas candidatas a eliminación (>3500). Revisar reglas de Etapa A."
        )

    # Etapa B
    print("\n[Etapa B] Reconstrucción selectiva 4 columnas desde PDFs...")
    textos_b, n_recons = ejecutar_etapa_b_pdf(df, textos_a, tags_a, solo_pdfs_locales=solo_pdfs_locales)
    print(f"    Intervenciones reconstruidas desde PDFs: {n_recons:,}")

    # Etapa C
    print("\n[Etapa C] Reparación determinística de OCR + diccionario histórico 1929–1939...")
    spell, whitelist = construir_diccionario_y_whitelist(df)
    textos_c: List[str] = []
    eliminadas_final = 0

    for idx, txt_b in enumerate(textos_b):
        if not txt_b:
            textos_c.append("")
            eliminadas_final += 1
            continue
        t_c = limpiar_etapa_c(txt_b, spell, whitelist)
        if es_puro_indice_o_anexo(t_c):
            textos_c.append("")
            eliminadas_final += 1
            continue
        textos_c.append(t_c)

    # Calibramos vocabulario válido de español parlamentario 1930 sobre todo el corpus limpio
    vocab_valido = enriquecer_vocabulario_desde_corpus(textos_c, spell, whitelist)
    # Segunda pasada rápida de guiones partidos usando vocab_valido enriquecido
    textos_c = [
        reparar_guiones_partidos(t, spell, vocab_valido) if t and "-" in t else t
        for t in textos_c
    ]

    severidades: List[int] = []
    motivos_col: List[str] = []
    for t_c in textos_c:
        if not t_c:
            severidades.append(0)
            motivos_col.append("ELIMINADA")
            continue
        sev, mots = evaluar_anomalia_fila(t_c, spell, vocab_valido)
        severidades.append(sev)
        motivos_col.append(",".join(mots))

    out_df = pd.DataFrame({
        "id_intervencion": df["id_intervencion"].values,
        "nombre_parl": df["nombre_parl"].values,
        "archivo_sesion": df["archivo_sesion"].values,
        "nro_pagina": df["nro_pagina"].values,
        "texto_original": df["texto_canonico"].fillna("").astype(str).values,
        "texto_abc": textos_c,
        "severidad": severidades,
        "motivos": motivos_col,
    })
    out_df.to_pickle(POST_ABC_PATH)

    c_sev = Counter(severidades)
    pals_t2 = sum(len(t.split()) for t, s in zip(textos_c, severidades) if s == 2 and t)
    pals_t1 = sum(len(t.split()) for t, s in zip(textos_c, severidades) if s == 1 and t)
    print("\n================= RESUMEN POST ETAPAS A + B + C =================")
    print(f"Total filas originales:       {len(out_df):,}")
    print(f"Eliminadas (anexo/índice):    {eliminadas_final:,}")
    print(f"Tier 2 (Anomalía Alta Qwen):  {c_sev[2]:,} filas (~{pals_t2:,} palabras)")
    print(f"Tier 1 (Anomalía Mod. Qwen):  {c_sev[1]:,} filas (~{pals_t1:,} palabras)")
    print(f"Tier 0 (Limpias sin LLM):     {sum(1 for t, s in zip(textos_c, severidades) if s == 0 and t):,} filas")
    print(f"Guardado estado intermedio:   {POST_ABC_PATH}")


# ---------------------------------------------------------------------------
# Fase --qwen (Etapa D con las 7 claves Groq y checkpoint XML resumable)
# ---------------------------------------------------------------------------
PROMPT_LOTE_XML = """Eres un paleógrafo y lingüista experto en los Diarios de Sesiones del Congreso Nacional Argentino (1929–1939).
Recibirás una o más intervenciones parlamentarias delimitadas por etiquetas <INT id="...">.
Corrige errores de OCR, ortografía accidental, tildes faltantes, palabras truncadas evidentes ('oficia' -> 'oficial', 'perte-' -> 'pertenece', 'nostros' -> 'nosotros') y puntuación en cada intervención respetando ESTAS REGLAS:
1. Conserva íntegramente el vocabulario parlamentario, giros formales ('Vuestra Honorabilidad', 'Honorable Cámara', 'quorum'), grafías legítimas de época ya presentes ('fué', 'dió', 'vió', 'éste', 'sólo'), nombres propios, leyes y cifras. NO modernices el estilo.
2. Si quedó algún resto de cornisa ('CONGRESO NACIONAL', 'CÁMARA DE...'), título suelto en mayúsculas, tabla numérica, nota al pie o lectura literal de proyecto/despacho ('PROYECTO DE LEY', 'Vuestra Comisión', '—Se lee:'), elimínalo conservando todo lo dicho por el orador. Si TODA la intervención es puro anexo sin discurso real, devuelve exactamente <<<ELIMINAR>>> dentro de su etiqueta.
3. NO resumas, NO inventes ni agregues explicaciones. Devuelve EXACTAMENTE los mismos bloques <INT id="...">texto corregido</INT> sin comentarios fuera de las etiquetas."""


def segmentar_en_grupos_oraciones(texto: str, target_palabras: int = 160) -> List[str]:
    """Divide un discurso extenso en bloques cohesivos de ~160 palabras respetando fin de oración."""
    oraciones = [o.strip() for o in re.split(r"(?<=[\.\?\!…])\s+|\n+", texto) if o.strip()]
    if not oraciones:
        return [texto] if texto.strip() else []
    grupos: List[str] = []
    actual: List[str] = []
    cnt = 0
    for orac in oraciones:
        nw = len(orac.split())
        if nw > 350:
            if actual:
                grupos.append(" ".join(actual))
                actual, cnt = [], 0
            pals = orac.split()
            for i in range(0, len(pals), target_palabras):
                grupos.append(" ".join(pals[i : i + target_palabras]))
            continue
        if cnt + nw > target_palabras and actual:
            grupos.append(" ".join(actual))
            actual = [orac]
            cnt = nw
        else:
            actual.append(orac)
            cnt += nw
    if actual:
        grupos.append(" ".join(actual))
    return grupos


RE_INFLEXION_ES = re.compile(
    r"(?:ando|iendo|yendo|r[ií]a[ns]?|[ií]amos|aremos|eremos|iremos|aron|ieron|aban|[ií]an|"
    r"mente|ci[oó]n|si[oó]n|ciones|siones|dad|dades|ismo|ismos|ista|istas|bles?|ados?|idas?|"
    r"amos|emos|imos|aste|iste|ndose|ndolo|ndola|ndole|ndoles|ndonos|rse|rlo|rla|rle|rles|rnos)$"
)
RE_OCR_PALABRA_CRITICA = re.compile(
    r"(?:[a-záéíóúñ][A-ZÁÉÍÓÚÑ]|[A-ZÁÉÍÓÚÑ]{2,}[a-záéíóúñ]|([A-Za-zÁÉÍÓÚÑáéíóúñ])\1\1|"
    r"[bcdfghjklmnpqrstvwxyz]{5,}|ñ[bcdfghjklmnpqrstvwxyz]|"
    r"[áéíóú][áéíóú]|f[bcdfghjkmnñpqstvwxyz]|[a-záéíóúñ]\d[a-záéíóúñ])"
)
RE_ESTRUCTURAL_RESIDUAL = re.compile(
    r"(?:[\^\*•~¬\|\\\[\]]|\b[a-záéíóúñ]{2,}-\s+[a-záéíóúñ]{2,}\b|"
    r"\b[A-Za-zÁÉÍÓÚÑáéíóúñ]{2,}[\.,][a-záéíóúñ]{2,}\b|"
    r"\b(?:CONGRESO\s+NACIONAL|(?:C[ÁA]MARA|CAMABA)\s+DE\s+(?:DIPUTADOS|SENADORES)|LEYES\s+SANCIONADAS|"
    r"NOMENCL[AÁ]TOR|INSERCI[OÓ]N\s+SOLICITADA|ASUNTOS\s+ENTRADOS|Vuestra\s+Comisi[oó]n|—\s*Se\s+lee\s*:|"
    r"PROYECTO\s+DE\s+LEY)\b|"
    r"(?:^|\s)Sr[\.,]\s+(?:Presidente|Secretario|Prosecretario|Ministro|[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s*\([^)]+\))?)\s*(?:\.)?\s*[—\-]{1,2}\s*[¡¿A-ZÁÉÍÓÚÑ\(]|"
    r"\(\d{1,2}\)\s*V[eé]ase\s+)"
)

EXCEPCIONES_CONSONANTES_PATCH = re.compile(r"(?:nstr|bstr|nscr|bscr|nsgr|dscr|xtr)")
DESACENTUACIONES_1930 = {
    ("fué", "fue"), ("dió", "dio"), ("vió", "vio"), ("sólo", "solo"),
    ("éste", "este"), ("ésta", "esta"), ("éstos", "estos"), ("éstas", "estas"),
    ("éso", "eso"), ("ésa", "esa"), ("aún", "aun"),
    ("jira", "gira"), ("obscuro", "oscuro"), ("obscura", "oscura"),
    ("obscuros", "oscuros"), ("obscuras", "oscuras"),
    ("subscripción", "suscripción"), ("subscripto", "suscripto"),
    ("substancia", "sustancia"), ("setiembre", "septiembre"),
}


def es_candidato_patch_qwen(texto: str, spell: SpellChecker, vocab: Set[str]) -> bool:
    """Detecta de forma quirúrgica si una intervención o segmento requiere revisión por parches Qwen."""
    if not texto:
        return False
    if RE_ESTRUCTURAL_RESIDUAL.search(texto):
        return True
    if ("«" in texto or "»" in texto) and texto.count("«") != texto.count("»") and re.search(r"[»«]\s+[a-záéíóúñ]", texto):
        return True
    txt_norm_c = EXCEPCIONES_CONSONANTES_PATCH.sub("tr", texto)
    if RE_OCR_PALABRA_CRITICA.search(txt_norm_c):
        return True

    toks = re.findall(r"\b[A-Za-zÁÉÍÓÚÑáéíóúñ]{3,}\b", texto)
    raras = 0
    for tok in toks:
        low = tok.lower()
        if low in vocab or low in spell or re.fullmatch(r"[ivxlcdm]{2,7}", low):
            continue
        if tok[0].isupper() and len(tok) >= 4:
            continue
        if len(low) >= 6 and RE_INFLEXION_ES.search(low):
            continue
        raras += 1

    n = max(len(toks), 1)
    if raras >= 4 and (raras / n) >= 0.08:
        return True
    if raras >= 1 and len(toks) <= 18:
        return True
    return False


def _solo_modernizacion_acento_1930(old: str, new: str) -> bool:
    """Rechaza parches cuyo único cambio sea modernizar grafías o tildes legítimas de los años 30."""
    p_old = old.split()
    p_new = new.split()
    if len(p_old) != len(p_new):
        return False
    hubo_modernizacion = False
    for a, b in zip(p_old, p_new):
        if a == b:
            continue
        if (a.lower(), b.lower()) in DESACENTUACIONES_1930:
            hubo_modernizacion = True
        else:
            return False
    return hubo_modernizacion


def _restaurar_acentos_1930(old: str, new: str) -> str:
    """Preserva grafías 'fué', 'dió', 'jira', 'obscuro', 'sólo', 'éste', etc. si estaban en el original."""
    res = new
    for hist, mod in DESACENTUACIONES_1930:
        if re.search(rf"\b{hist}\b", old, re.IGNORECASE) and not re.search(rf"\b{mod}\b", old, re.IGNORECASE):
            res = re.sub(rf"\b{mod}\b", lambda m: hist.capitalize() if m.group(0)[0].isupper() else hist, res)
    return res


def aplicar_parches_con_detalle(
    texto: str, parches_val, permitir_eliminar: bool = True
) -> Tuple[str, List[Tuple[str, str]]]:
    """Aplica de forma segura parches JSON y retorna `(texto_resultante, parches_aplicados)`."""
    from curacion_intervenciones.curador_ia import es_delirio

    if parches_val == "ELIMINAR":
        if not permitir_eliminar:
            return texto, []
        if len(texto.split()) > 50:
            return texto, []
        if re.search(r"\b(señor|presidente|diputado|senador|pido\s+la\s+palabra|s[ií]|no|apoyado|muy\s+bien|exactamente)\b", texto, re.I):
            return texto, []
        return "", [("<<<ELIMINAR>>>", "")]

    if not isinstance(parches_val, list):
        return texto, []

    actual = texto
    aplicados: List[Tuple[str, str]] = []
    for par in parches_val:
        if not (isinstance(par, (list, tuple)) and len(par) == 2):
            continue
        old, new = par[0], par[1]
        if not isinstance(old, str) or not isinstance(new, str):
            continue
        if not old or old == new or old not in actual:
            continue
        if es_delirio(new):
            continue
        if len(new) > len(old) * 2.5 + 40:
            continue
        new_hist = _restaurar_acentos_1930(old, new)
        if _solo_modernizacion_acento_1930(old, new_hist) or old == new_hist:
            continue
        reemp = actual.replace(old, new_hist, 1 if len(old) < 6 else -1)
        if reemp != actual:
            actual = reemp
            aplicados.append((old, new_hist))

    actual = re.sub(r"\s{2,}", " ", actual).strip()
    # Guardia anti-mutilación accidental
    if len(texto) >= 120 and len(actual) < len(texto) * 0.35:
        tiene_ruido_ext = bool(re.search(r"LEYES SANCIONADAS|CONGRESO NACIONAL|PROYECTO DE LEY|Vuestra Comisi[oó]n|—\s*Se lee:", texto))
        if not tiene_ruido_ext:
            return texto, []
    if actual == texto:
        return texto, []
    return actual, aplicados


def aplicar_parches_seguros(texto: str, parches_val, permitir_eliminar: bool = True) -> str:
    """Aplica de forma segura parches JSON verificando delirios, modernizaciones y truncamientos."""
    res, _ = aplicar_parches_con_detalle(texto, parches_val, permitir_eliminar=permitir_eliminar)
    return res


def parsear_json_dict_seguro(raw_txt: str) -> Optional[Dict]:
    """
    Parsea la respuesta JSON del modelo de forma estrictamente lineal O(N).
    Inmune a backtracking exponencial ante JSON truncados por límite de tokens.
    """
    if not raw_txt:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt.strip(), flags=re.IGNORECASE).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass

    dec = json.JSONDecoder()
    inicio = s.find("{")
    if inicio != -1:
        try:
            obj, _ = dec.raw_decode(s, inicio)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

    # Recuperación parcial lineal O(N) de entradas completas en JSON cortados
    recup: Dict = {}
    for m_key in re.finditer(r'"(\d+(?:_\d+)?)"\s*:\s*', s):
        km = m_key.group(1)
        pos = m_key.end()
        if pos >= len(s):
            continue
        if s[pos] == "[":
            try:
                val, _ = dec.raw_decode(s, pos)
                if isinstance(val, list):
                    recup[km] = val
            except Exception:
                # Recuperación de pares completos en arreglos truncados
                pares = []
                for m_pair in re.finditer(r'\[\s*"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"\s*\]', s[pos:]):
                    try:
                        orig_str = json.loads(f'"{m_pair.group(1)}"')
                        corr_str = json.loads(f'"{m_pair.group(2)}"')
                        pares.append([orig_str, corr_str])
                    except Exception:
                        pares.append([m_pair.group(1), m_pair.group(2)])
                if pares:
                    recup[km] = pares
        elif s.startswith('"ELIMINAR"', pos):
            recup[km] = "ELIMINAR"
    return recup if recup else None


def _formatear_eta(segundos: float) -> str:
    if segundos <= 0 or segundos != segundos:
        return "0s"
    seg = int(round(segundos))
    h, rem = divmod(seg, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"~{h}h {m:02d}m"
    if m > 0:
        return f"~{m}m {s:02d}s"
    return f"~{s}s"


def verificar_escritura_supabase() -> Tuple[bool, str, str, str]:
    """Verifica con un PATCH inofensivo (id=-1) si SUPABASE_KEY en .env tiene permiso de escritura."""
    import requests
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env", override=True)
    url = (os.getenv("SUPABASE_URL") or "https://ddrnsuylomdlbgoqezvz.supabase.co").strip().rstrip("/")
    key = (os.getenv("SUPABASE_KEY") or "").strip().strip('"').strip("'")
    if not key:
        return False, url, "", "SUPABASE_KEY no está definida en .env"
    try:
        r = requests.patch(
            f"{url}/rest/v1/intervenciones?id_intervencion=eq.-1",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
            json={"texto_canonico": ""},
            timeout=12,
        )
        if r.status_code in (200, 204):
            return True, url, key, "OK"
        return False, url, key, f"HTTP {r.status_code}: {r.text[:140]}"
    except Exception as e:
        return False, url, key, str(e)


PROMPT_PARCHES_JSON = """Eres paleógrafo experto en los Diarios de Sesiones del Congreso Nacional Argentino (1929–1939).
Recibirás varios fragmentos delimitados por <INT id="CLAVE">texto</INT>.
Para cada CLAVE que tenga errores de OCR, ortografía accidental, palabras partidas/truncas ('oficia'->'oficial', 'efi- cíente'->'eficiente', 'nostros'->'nosotros'), tildes faltantes o restos de cornisas/títulos/tablas/notas/proyectos leídos ('CONGRESO NACIONAL', 'PROYECTO DE LEY', 'Vuestra Comisión', '—Se lee:'), devuelve PARCHES exactos de reemplazo en JSON.

REGLAS ESTRICTAS:
1. Formato JSON ÚNICO: {"CLAVE": [["subcadena_exacta_original", "subcadena_corregida"], ...]}
2. Omite del JSON las CLAVES que ya estén bien escritas (o usa lista vacía). Si un bloque entero es 100% anexo/índice/tabla sin discurso hablado real, usa {"CLAVE": "ELIMINAR"}.
3. "subcadena_exacta_original" DEBE aparecer carácter por carácter igual al texto recibido (usa tramos breves de 1 a 6 palabras).
4. PROHIBIDO modernizar vocabulario o grafías de 1930 ya correctas ('fué', 'dió', 'vió', 'sólo', 'éste', 'quorum', 'Vuestra Honorabilidad'). NO resumas ni inventes texto."""


async def ejecutar_etapa_d_qwen(
    max_tier: int = 2,
    limite_filas: Optional[int] = None,
    max_minutos: Optional[float] = None,
    priorizar_estructurales: bool = False,
) -> None:
    import requests
    from curacion_intervenciones.groq_qwen_pool import (
        AsyncQwenGroqPool,
        DeadlineExceededError,
        QuotaExhaustedError,
    )

    if not POST_ABC_PATH.exists():
        print("[*] No existe post_abc local; sincronizando estado vivo desde Supabase...", flush=True)
        sync_post_abc_desde_supabase()

    df = pd.read_pickle(POST_ABC_PATH)
    # Cargar checkpoint previo si existe
    hechos: Dict[int, str] = {}
    if CHECKPOINT_QWEN_PATH.exists():
        with open(CHECKPOINT_QWEN_PATH, "r", encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                obj = json.loads(ln)
                hechos[int(obj["id"])] = obj["texto"]

    spell, wl = construir_diccionario_y_whitelist(df)
    vocab_valido = enriquecer_vocabulario_desde_corpus(df["texto_abc"].fillna("").tolist(), spell, wl)

    activas = df[df["texto_abc"] != ""].copy()
    if max_tier >= 2:
        activas = activas[activas["severidad"] >= 1]
    activas = activas[~activas["id_intervencion"].isin(hechos)]
    mask_quir = activas["texto_abc"].map(lambda t: es_candidato_patch_qwen(str(t), spell, vocab_valido))
    pendientes = activas[mask_quir].copy()
    pendientes["prio_est"] = pendientes["texto_abc"].map(lambda t: 1 if RE_ESTRUCTURAL_RESIDUAL.search(str(t)) else 0)
    if priorizar_estructurales:
        pendientes = pendientes.sort_values(
            by=["prio_est", "severidad", "id_intervencion"], ascending=[False, False, True]
        )
    else:
        pendientes = pendientes.sort_values(by=["id_intervencion"], ascending=[True])
    if limite_filas is not None:
        pendientes = pendientes.head(limite_filas)

    total_pend = len(pendientes)
    tope_txt = f"{max_minutos:.1f} min" if max_minutos is not None else "sin límite"
    print(
        f"[Etapa D JSON-Patch] Checkpoint previo: {len(hechos):,} | Cola quirúrgica pendiente: {total_pend:,} "
        f"(estructurales={int(pendientes['prio_est'].sum()):,}) | Tope reloj: {tope_txt}",
        flush=True,
    )
    if total_pend == 0:
        print("[*] No quedan intervenciones pendientes en la cola quirúrgica.", flush=True)
        return

    sb_ok, sb_url, sb_key, sb_msg = verificar_escritura_supabase()
    sb_session = None
    sb_headers: Dict[str, str] = {}
    if sb_ok:
        sb_session = requests.Session()
        sb_headers = {
            "apikey": sb_key,
            "Authorization": f"Bearer {sb_key}",
            "Content-Type": "application/json",
            "Prefer": "return=minimal",
        }
        print("[Supabase] Escritura en vivo ACTIVA: cada intervención corregida se actualiza directamente en la base.", flush=True)
    else:
        print(
            f"[Supabase] AVISO: escritura REST inactiva ({sb_msg}). "
            f"Los cambios se guardan en local; cuando actualices SUPABASE_KEY en .env, ejecutá: "
            f"python -u curacion_intervenciones/curador_integral.py --subir-a-supabase",
            flush=True,
        )

    # Lotes compactos <= 480 palabras con max_tokens=750 para nunca truncar JSON
    lotes_json: List[List[Tuple[int, str]]] = []
    lote_actual: List[Tuple[int, str]] = []
    pals_actual = 0

    largas_base: Dict[int, List[str]] = {}
    largas_pendientes: Dict[int, int] = {}
    largas_tuvieron_error: Dict[int, bool] = {}
    largas_parches: Dict[int, List[Tuple[str, str]]] = {}
    lotes_seg_json: List[List[Tuple[int, int, str]]] = []
    lote_seg_act: List[Tuple[int, int, str]] = []
    pals_seg_act = 0
    largas_limpias_directas: List[Tuple[int, str]] = []

    for _, row in pendientes.iterrows():
        iid = int(row["id_intervencion"])
        txt = str(row["texto_abc"])
        nw = len(txt.split())
        if nw == 0:
            continue
        if nw < 350:
            if (pals_actual + nw > 480 or len(lote_actual) >= 7) and lote_actual:
                lotes_json.append(lote_actual)
                lote_actual = []
                pals_actual = 0
            lote_actual.append((iid, txt))
            pals_actual += nw
        else:
            grupos = segmentar_en_grupos_oraciones(txt, target_palabras=130)
            idxs_anom = [gi for gi, g in enumerate(grupos) if es_candidato_patch_qwen(g, spell, vocab_valido)]
            if not idxs_anom:
                largas_limpias_directas.append((iid, txt))
                continue
            largas_base[iid] = grupos
            largas_pendientes[iid] = len(idxs_anom)
            largas_tuvieron_error[iid] = False
            largas_parches[iid] = []
            for gi in idxs_anom:
                gtxt = grupos[gi]
                gnw = len(gtxt.split())
                if (pals_seg_act + gnw > 480 or len(lote_seg_act) >= 4) and lote_seg_act:
                    lotes_seg_json.append(lote_seg_act)
                    lote_seg_act = []
                    pals_seg_act = 0
                lote_seg_act.append((iid, gi, gtxt))
                pals_seg_act += gnw

    if lote_actual:
        lotes_json.append(lote_actual)
    if lote_seg_act:
        lotes_seg_json.append(lote_seg_act)

    if largas_limpias_directas:
        with open(CHECKPOINT_QWEN_PATH, "a", encoding="utf-8") as fh:
            for iid, txt in largas_limpias_directas:
                fh.write(json.dumps({"id": iid, "texto": txt}, ensure_ascii=False) + "\n")
                hechos[iid] = txt

    pals_cortas = sum(sum(len(t.split()) for _, t in l) for l in lotes_json)
    pals_segs = sum(sum(len(t.split()) for _, _, t in l) for l in lotes_seg_json)
    print(
        f"    Plan JSON-Patch Groq: {len(lotes_json):,} lotes cortas ({pals_cortas:,} pal.) "
        f"+ {len(lotes_seg_json):,} lotes seg. largas ({pals_segs:,} pal. en {len(largas_base):,} filas) "
        f"| {len(largas_limpias_directas):,} largas sin anomalías",
        flush=True,
    )

    t0 = time.monotonic()
    deadline = (t0 + max(10.0, max_minutos * 60.0)) if max_minutos is not None else None
    pool = AsyncQwenGroqPool(deadline=deadline, verbose=True)
    print(f"    [*] {pool.resumen()}", flush=True)
    semaforo = asyncio.Semaphore(len(pool.slots))
    lock_archivo = asyncio.Lock()
    completadas = len(largas_limpias_directas)
    modificadas = 0
    subidas_db = 0
    errores_json = 0

    def _subir_fila_sync(iid: int, txt_nuevo: str) -> bool:
        if not sb_session:
            return False
        r = sb_session.patch(
            f"{sb_url}/rest/v1/intervenciones?id_intervencion=eq.{iid}",
            headers=sb_headers,
            json={"texto_canonico": txt_nuevo},
            timeout=15,
        )
        return r.status_code in (200, 204)

    async def _guardar(pares: List[Tuple[int, str, List[Tuple[str, str]]]]):
        nonlocal completadas, modificadas, subidas_db
        mod_en_lote: List[Tuple[int, str, int]] = []
        async with lock_archivo:
            with (
                open(CHECKPOINT_QWEN_PATH, "a", encoding="utf-8") as fh,
                open(PATCHES_QWEN_PATH, "a", encoding="utf-8") as fp,
            ):
                for iid, txt, aplicados in pares:
                    fh.write(json.dumps({"id": iid, "texto": txt}, ensure_ascii=False) + "\n")
                    hechos[iid] = txt
                    if aplicados:
                        modificadas += 1
                        mod_en_lote.append((iid, txt, len(aplicados)))
                        fp.write(
                            json.dumps(
                                {"id": iid, "parches": [[o, n] for o, n in aplicados], "texto": txt},
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
            completadas += len(pares)

        if sb_session and mod_en_lote:
            for iid, txt_n, _ in mod_en_lote:
                try:
                    ok_up = await asyncio.to_thread(_subir_fila_sync, iid, txt_n)
                    if ok_up:
                        async with lock_archivo:
                            subidas_db += 1
                    else:
                        print(f"    [!] Error HTTP subiendo ID={iid} a Supabase.", flush=True)
                except Exception as e_up:
                    print(f"    [!] Error subiendo ID={iid} a Supabase: {e_up}", flush=True)

        async with lock_archivo:
            dt = max(1.0, time.monotonic() - t0)
            hechas_api = max(1, completadas - len(largas_limpias_directas))
            vel = hechas_api / dt
            faltan = max(0, total_pend - completadas)
            pct = (completadas / max(total_pend, 1)) * 100.0
            eta_s = (faltan / vel) if vel > 0 else 0.0
            ids_lote = [iid for iid, _, _ in pares]
            id_ini, id_fin = min(ids_lote), max(ids_lote)
            rango_id = f"ID={id_ini}" if id_ini == id_fin else f"ID={id_ini}..{id_fin}"
            extra_db = f" | Subidas DB: {subidas_db:,}" if sb_session else ""
            print(
                f"    [Progreso] {rango_id} | {completadas:,}/{total_pend:,} ({pct:.2f}%) | "
                f"Faltan: {faltan:,} | Mod: {modificadas:,}{extra_db} | "
                f"Veloc: {vel:.2f} filas/s | ETA: {_formatear_eta(eta_s)} | {pool.resumen()}",
                flush=True,
            )
            if mod_en_lote:
                resumen_mods = ", ".join(f"ID {iid} ({np} p.)" for iid, _, np in mod_en_lote[:5])
                if len(mod_en_lote) > 5:
                    resumen_mods += f" (+{len(mod_en_lote) - 5} más)"
                print(f"       -> Corregidas: {resumen_mods}", flush=True)

    async def _llamar_json_lote(cuerpo: str, pals_in: int) -> Optional[Dict]:
        est_in = int(pals_in * 1.45) + 320
        msgs = [
            {"role": "system", "content": PROMPT_PARCHES_JSON},
            {"role": "user", "content": cuerpo},
        ]
        resp_txt, _ = await pool.chat(
            msgs,
            max_tokens=1200,
            temperature=0.0,
            estimated_tokens=est_in,
            estimated_out_tokens=400,
        )
        return parsear_json_dict_seguro(resp_txt)

    async def _procesar_lote(items: List[Tuple[int, str]]):
        nonlocal errores_json
        async with semaforo:
            cuerpo = "\n".join(f'<INT id="{iid}">{txt}</INT>' for iid, txt in items)
            pals_in = sum(len(t.split()) for _, t in items)
            data = None
            try:
                data = await _llamar_json_lote(cuerpo, pals_in)
            except QuotaExhaustedError:
                raise
            except Exception as e:
                print(f" [!] Lote JSON error: {e}", flush=True)

            if data is None and len(items) > 1:
                mit = len(items) // 2
                for sub in (items[:mit], items[mit:]):
                    c_sub = "\n".join(f'<INT id="{iid}">{txt}</INT>' for iid, txt in sub)
                    p_sub = sum(len(t.split()) for _, t in sub)
                    try:
                        d_sub = await _llamar_json_lote(c_sub, p_sub)
                        if d_sub is not None:
                            res_sub = []
                            for iid, orig in sub:
                                val_s = d_sub.get(str(iid))
                                txt_n, aps_s = (
                                    aplicar_parches_con_detalle(orig, val_s, True) if val_s else (orig, [])
                                )
                                res_sub.append((iid, txt_n, aps_s if txt_n != orig else []))
                            await _guardar(res_sub)
                        else:
                            errores_json += 1
                    except QuotaExhaustedError:
                        raise
                    except Exception:
                        errores_json += 1
                return

            if data is None:
                # No guardamos filas no parseadas en checkpoint
                errores_json += 1
                return

            salida_guardar: List[Tuple[int, str, List[Tuple[str, str]]]] = []
            for iid, orig in items:
                val = data.get(str(iid))
                nuevo, aps = aplicar_parches_con_detalle(orig, val, permitir_eliminar=True) if val else (orig, [])
                salida_guardar.append((iid, nuevo, aps if nuevo != orig else []))
            await _guardar(salida_guardar)

    async def _procesar_lote_seg(items: List[Tuple[int, int, str]]):
        nonlocal errores_json
        async with semaforo:
            cuerpo = "\n".join(f'<INT id="{iid}_{gi}">{txt}</INT>' for iid, gi, txt in items)
            pals_in = sum(len(t.split()) for _, _, t in items)
            data = None
            try:
                data = await _llamar_json_lote(cuerpo, pals_in)
            except QuotaExhaustedError:
                raise
            except Exception as e:
                print(f" [!] Lote SEG JSON error: {e}", flush=True)

            if data is None and len(items) > 1:
                mit = len(items) // 2
                d_merged: Dict = {}
                ok_part = False
                for sub in (items[:mit], items[mit:]):
                    c_sub = "\n".join(f'<INT id="{iid}_{gi}">{txt}</INT>' for iid, gi, txt in sub)
                    p_sub = sum(len(t.split()) for _, _, t in sub)
                    try:
                        d_s = await _llamar_json_lote(c_sub, p_sub)
                        if d_s is not None:
                            d_merged.update(d_s)
                            ok_part = True
                    except QuotaExhaustedError:
                        raise
                    except Exception:
                        pass
                if ok_part:
                    data = d_merged

            hubo_err_lote = (data is None)
            if hubo_err_lote:
                errores_json += 1
                data = {}

            listas_guardar: List[Tuple[int, str, List[Tuple[str, str]]]] = []
            async with lock_archivo:
                for iid, gi, orig in items:
                    clave = f"{iid}_{gi}"
                    if hubo_err_lote:
                        largas_tuvieron_error[iid] = True
                    else:
                        val = data.get(clave)
                        if val:
                            # Nunca permitimos ELIMINAR sobre un segmento aislado de un discurso largo
                            seg_n, aps_seg = aplicar_parches_con_detalle(orig, val, permitir_eliminar=False)
                            largas_base[iid][gi] = seg_n
                            if aps_seg:
                                largas_parches[iid].extend(aps_seg)
                    largas_pendientes[iid] -= 1
                    if largas_pendientes[iid] <= 0:
                        if not largas_tuvieron_error.get(iid, False):
                            ensamblado = re.sub(r"\s{2,}", " ", " ".join(s for s in largas_base[iid] if s)).strip()
                            orig_full = str(df.loc[df["id_intervencion"] == iid, "texto_abc"].iloc[0])
                            aps_tot = largas_parches.get(iid, []) if ensamblado != orig_full else []
                            listas_guardar.append((iid, ensamblado, aps_tot))
                        del largas_base[iid]
                        del largas_pendientes[iid]
                        largas_tuvieron_error.pop(iid, None)
                        largas_parches.pop(iid, None)

            if listas_guardar:
                await _guardar(listas_guardar)

    # Ordenamos todos los lotes por min(id_intervencion) para avanzar en orden creciente de ID
    trabajos: List[Tuple[int, str, object]] = []
    for l_c in lotes_json:
        trabajos.append((min(iid for iid, _ in l_c), "corta", l_c))
    for l_s in lotes_seg_json:
        trabajos.append((min(iid for iid, _, _ in l_s), "seg", l_s))
    if not priorizar_estructurales:
        trabajos.sort(key=lambda it: (it[0], 0 if it[1] == "corta" else 1))

    bloque_tareas = 14
    i_trabajo = 0
    try:
        while i_trabajo < len(trabajos):
            sub = trabajos[i_trabajo : i_trabajo + bloque_tareas]
            coros = [
                _procesar_lote(item) if kind == "corta" else _procesar_lote_seg(item)  # type: ignore[arg-type]
                for _, kind, item in sub
            ]
            try:
                if deadline is not None:
                    restante = deadline - time.monotonic()
                    if restante <= 0:
                        raise DeadlineExceededError(f"Tope de {max_minutos:.1f} min alcanzado.")
                    await asyncio.wait_for(asyncio.gather(*coros), timeout=max(30.0, restante + 15.0))
                else:
                    await asyncio.gather(*coros)
                i_trabajo += len(sub)
            except (DeadlineExceededError, asyncio.TimeoutError) as te:
                print(f"\n[*] Tope de tiempo alcanzado ({te}). Progreso guardado en {CHECKPOINT_QWEN_PATH}", flush=True)
                break
            except QuotaExhaustedError as qe:
                print(
                    f"\n[!] Pausa por cuota en Groq: {qe}. "
                    f"Reintentando automáticamente en 60 segundos (la ejecución NO se corta)...",
                    flush=True,
                )
                await asyncio.sleep(60.0)
    except KeyboardInterrupt:
        print(f"\n[*] Interrumpido por usuario (Ctrl+C). Progreso guardado en {CHECKPOINT_QWEN_PATH}", flush=True)
    finally:
        # Ensamblamos solo si ya tenía parches aplicados sin error (para no grabar texto sin curar al interrumpir)
        restantes_ensamblar = [
            (iid, re.sub(r"\s{2,}", " ", " ".join(s for s in grps if s)).strip(), largas_parches.get(iid, []))
            for iid, grps in largas_base.items()
            if not largas_tuvieron_error.get(iid, False)
            and re.sub(r"\s{2,}", " ", " ".join(s for s in grps if s)).strip()
            != str(df.loc[df["id_intervencion"] == iid, "texto_abc"].iloc[0])
        ]
        if restantes_ensamblar:
            with (
                open(CHECKPOINT_QWEN_PATH, "a", encoding="utf-8") as fh,
                open(PATCHES_QWEN_PATH, "a", encoding="utf-8") as fp,
            ):
                for iid, txt, aps in restantes_ensamblar:
                    fh.write(json.dumps({"id": iid, "texto": txt}, ensure_ascii=False) + "\n")
                    hechos[iid] = txt
                    if aps:
                        modificadas += 1
                        fp.write(
                            json.dumps(
                                {"id": iid, "parches": [[o, n] for o, n in aps], "texto": txt},
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                        if sb_session:
                            try:
                                if _subir_fila_sync(iid, txt):
                                    subidas_db += 1
                            except Exception:
                                pass
        if sb_session:
            sb_session.close()
        print(
            f"\n[Etapa D JSON-Patch Resumen] Completadas esta corrida: {completadas:,}/{total_pend:,} | "
            f"Faltan: {max(0, total_pend - completadas):,} | Modificadas: {modificadas:,} | "
            f"Subidas DB: {subidas_db:,} | Errores JSON: {errores_json:,}",
            flush=True,
        )
        print(f"    {pool.resumen()}", flush=True)
        await pool.close()


# ---------------------------------------------------------------------------
# Fase --exportar-sql (genera lotes SQL seguros + actualiza caché local)
# ---------------------------------------------------------------------------
def _dollar_quote(texto: str, idx: int) -> str:
    tag = f"$q{idx}$"
    while tag in texto:
        idx += 100
        tag = f"$x{idx}$"
    return f"{tag}{texto}{tag}"


def normalizar_para_dashboard(texto: str) -> str:
    """Replica exactamente la normalización usada por Creacion_graficos/generar_dashboard_ner.py."""
    from Creacion_graficos.bancas_diputados import normalizar_texto_busqueda
    return normalizar_texto_busqueda(texto)


def ejecutar_exportar_sql() -> None:
    if not POST_ABC_PATH.exists():
        raise FileNotFoundError("Falta post_abc_intervenciones.pkl.gz")

    df_abc = pd.read_pickle(POST_ABC_PATH)
    qwen_map: Dict[int, str] = {}
    if CHECKPOINT_QWEN_PATH.exists():
        with open(CHECKPOINT_QWEN_PATH, "r", encoding="utf-8") as fh:
            for ln in fh:
                if ln.strip():
                    o = json.loads(ln)
                    qwen_map[int(o["id"])] = o["texto"]

    final_texts: List[str] = []
    for _, row in df_abc.iterrows():
        iid = int(row["id_intervencion"])
        txt = qwen_map[iid] if iid in qwen_map else str(row["texto_abc"])
        txt = txt.replace("\x00", "").strip()
        if txt == "<<<ELIMINAR>>>" or es_puro_indice_o_anexo(txt):
            txt = ""
        final_texts.append(txt)

    df_abc["texto_final_curado"] = final_texts

    cambios_upd = []
    ids_eliminar = []
    for _, row in df_abc.iterrows():
        iid = int(row["id_intervencion"])
        orig = str(row["texto_original"])
        fin = str(row["texto_final_curado"])
        if not fin:
            ids_eliminar.append(iid)
        elif fin != orig:
            cambios_upd.append((iid, fin))

    SQL_BATCH_DIR.mkdir(parents=True, exist_ok=True)
    for old_sql in SQL_BATCH_DIR.glob("*.sql"):
        old_sql.unlink()

    # Empaquetamos UPDATES manteniendo cada SQL por debajo de 500 KB (~700 filas) bajo el límite de execute_sql MCP
    max_bytes = 500_000
    lotes_upd = []
    actual: List[Tuple[int, str]] = []
    bytes_act = 200
    for iid, txt in cambios_upd:
        item_bytes = len(txt.encode("utf-8")) + 40
        if actual and (bytes_act + item_bytes > max_bytes or len(actual) >= 700):
            lotes_upd.append(actual)
            actual = []
            bytes_act = 200
        actual.append((iid, txt))
        bytes_act += item_bytes
    if actual:
        lotes_upd.append(actual)

    for idx_l, lote in enumerate(lotes_upd, start=1):
        vals = ",\n".join(f"({iid}, {_dollar_quote(txt, iid)})" for iid, txt in lote)
        sql = (
            "UPDATE public.intervenciones AS i\n"
            "SET texto_canonico = v.texto\n"
            f"FROM (VALUES\n{vals}\n) AS v(id_intervencion, texto)\n"
            "WHERE i.id_intervencion = v.id_intervencion;"
        )
        (SQL_BATCH_DIR / f"update_{idx_l:04d}.sql").write_text(sql, encoding="utf-8")

    # Empaquetamos DELETES en lotes de 400 IDs
    lotes_del = [ids_eliminar[i : i + 400] for i in range(0, len(ids_eliminar), 400)]
    for idx_d, ld in enumerate(lotes_del, start=1):
        sql = (
            "DELETE FROM public.intervenciones\n"
            f"WHERE id_intervencion IN ({','.join(str(x) for x in ld)});"
        )
        (SQL_BATCH_DIR / f"delete_{idx_d:04d}.sql").write_text(sql, encoding="utf-8")

    # Guardamos manifiesto
    manifiesto = {
        "total_filas": len(df_abc),
        "actualizadas": len(cambios_upd),
        "eliminadas": len(ids_eliminar),
        "sin_cambios": len(df_abc) - len(cambios_upd) - len(ids_eliminar),
        "qwen_aplicadas": len(qwen_map),
        "archivos_update": len(lotes_upd),
        "archivos_delete": len(lotes_del),
    }
    (SQL_BATCH_DIR / "manifest.json").write_text(json.dumps(manifiesto, indent=2), encoding="utf-8")
    df_abc.to_pickle(SCRATCH_DIR / "final_curado_intervenciones.pkl.gz")
    print("[*] SQL exportado:", json.dumps(manifiesto, ensure_ascii=False))


def descargar_intervenciones_supabase() -> Dict[int, str]:
    """Descarga id_intervencion -> texto_canonico desde Supabase usando lectura pública RLS."""
    import requests
    from dotenv import load_dotenv

    load_dotenv(ROOT_DIR / ".env")
    url = (os.getenv("SUPABASE_URL") or "https://ddrnsuylomdlbgoqezvz.supabase.co").strip().rstrip("/")
    pub_key = SUPABASE_PUBLISHABLE_KEY

    sess = requests.Session()
    headers = {
        "apikey": pub_key,
        "Authorization": f"Bearer {pub_key}",
        "Accept": "application/json",
    }
    mapa: Dict[int, str] = {}
    step = 1000
    ultimo_id = 0
    while True:
        r = sess.get(
            f"{url}/rest/v1/intervenciones?select=id_intervencion,texto_canonico&id_intervencion=gt.{ultimo_id}&order=id_intervencion.asc&limit={step}",
            headers=headers,
            timeout=30,
        )
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        for row in batch:
            rid = int(row["id_intervencion"])
            mapa[rid] = row.get("texto_canonico") or ""
            ultimo_id = rid
        if len(batch) < step:
            break
    print(f"[*] Descargadas {len(mapa):,} intervenciones vivas desde Supabase.")
    return mapa


def sync_post_abc_desde_supabase() -> None:
    """Actualiza post_abc_intervenciones.pkl.gz con los textos actuales en Supabase en vivo."""
    mapa_supa = descargar_intervenciones_supabase()
    df_post = pd.read_pickle(POST_ABC_PATH)
    df_post = df_post[df_post["id_intervencion"].isin(mapa_supa)].copy()
    df_post["texto_abc"] = df_post["id_intervencion"].map(mapa_supa).fillna("")

    df_cache = pd.read_pickle(CACHE_PATH)
    spell, wl = construir_diccionario_y_whitelist(df_cache)
    vocab_valido = enriquecer_vocabulario_desde_corpus(df_post["texto_abc"].tolist(), spell, wl)

    sevs, mots = [], []
    for t in df_post["texto_abc"]:
        if not t:
            sevs.append(0)
            mots.append("ELIMINADA")
        else:
            sv, mt = evaluar_anomalia_fila(str(t), spell, vocab_valido)
            sevs.append(sv)
            mots.append(",".join(mt))
    df_post["severidad"] = sevs
    df_post["motivos"] = mots
    df_post.to_pickle(POST_ABC_PATH)
    c_sev = Counter(sevs)
    print(f"[Sync Supabase -> post_abc] Activas={len(df_post):,} | T2={c_sev[2]:,} | T1={c_sev[1]:,} | T0={c_sev[0]:,}")


def actualizar_cache_local(desde_supabase: bool = False) -> None:
    """Sincroniza Creacion_graficos/cache_intervenciones_enriquecidas.pkl.gz tras subir a Supabase."""
    if desde_supabase:
        mapa_fin = descargar_intervenciones_supabase()
    else:
        ruta_fin = SCRATCH_DIR / "final_curado_intervenciones.pkl.gz"
        if not ruta_fin.exists():
            raise FileNotFoundError("Primero ejecutá `--exportar-sql` o pasá `--sync-desde-supabase`.")
        df_fin = pd.read_pickle(ruta_fin)
        mapa_fin = dict(zip(df_fin["id_intervencion"], df_fin["texto_final_curado"]))

    df_cache = pd.read_pickle(CACHE_PATH)
    df_cache["texto_canonico"] = df_cache["id_intervencion"].map(mapa_fin).fillna("")
    df_cache = df_cache[df_cache["texto_canonico"] != ""].copy()
    df_cache["texto_final"] = df_cache["texto_canonico"]
    df_cache["num_palabras"] = df_cache["texto_canonico"].str.split().str.len().astype(int)
    if "texto_normalizado" in df_cache.columns:
        df_cache["texto_normalizado"] = df_cache["texto_canonico"].map(normalizar_para_dashboard)

    df_cache.to_pickle(CACHE_PATH)
    print(f"[*] Caché local sincronizada: {len(df_cache):,} filas activas guardadas en {CACHE_PATH}")


def repulir_ac_sobre_post_abc() -> None:
    """Re-aplica Etapas A+C sobre post_abc_intervenciones preservando reconstrucciones de Etapa B."""
    df_post = pd.read_pickle(POST_ABC_PATH)
    df_cache = pd.read_pickle(CACHE_PATH)
    spell, wl = construir_diccionario_y_whitelist(df_cache)

    t_out: List[str] = []
    for _, row in df_post.iterrows():
        t_cur = str(row["texto_abc"] or "")
        # Si fue vaciada en una corrida previa, re-evaluamos desde texto_original para no perder rescates nuevos
        if not t_cur:
            t_cur = str(row["texto_original"] or "")
        if not t_cur:
            t_out.append("")
            continue
        t_a, _ = limpiar_etapa_a(t_cur, str(row.get("nombre_parl") or ""))
        if not t_a:
            t_out.append("")
            continue
        t_c = limpiar_etapa_c(t_a, spell, wl)
        t_out.append("" if es_puro_indice_o_anexo(t_c) else t_c)

    vocab_valido = enriquecer_vocabulario_desde_corpus(t_out, spell, wl)
    t_out = [reparar_guiones_partidos(t, spell, vocab_valido) if t and "-" in t else t for t in t_out]

    sevs, mots = [], []
    for t in t_out:
        if not t:
            sevs.append(0)
            mots.append("ELIMINADA")
        else:
            sv, mt = evaluar_anomalia_fila(t, spell, vocab_valido)
            sevs.append(sv)
            mots.append(",".join(mt))

    df_post["texto_abc"] = t_out
    df_post["severidad"] = sevs
    df_post["motivos"] = mots
    df_post.to_pickle(POST_ABC_PATH)
    c_sev = Counter(sevs)
    print(f"[Repulido A+C] Eliminadas={(df_post['texto_abc']=='').sum()} | T2={c_sev[2]:,} | T1={c_sev[1]:,} | T0={c_sev[0]:,}")


def subir_patches_a_supabase() -> None:
    """Sube todas las intervenciones corregidas registradas en `curacion_qwen_patches.jsonl` a Supabase."""
    import requests

    if not PATCHES_QWEN_PATH.exists():
        print(f"[!] No existe archivo de parches: {PATCHES_QWEN_PATH}", flush=True)
        return

    por_id: Dict[int, str] = {}
    with open(PATCHES_QWEN_PATH, "r", encoding="utf-8") as fh:
        for ln in fh:
            ln = ln.strip()
            if not ln:
                continue
            obj = json.loads(ln)
            por_id[int(obj["id"])] = str(obj["texto"])

    if not por_id:
        print("[*] No hay parches modificados para subir.", flush=True)
        return

    sb_ok, sb_url, sb_key, sb_msg = verificar_escritura_supabase()
    if not sb_ok:
        raise RuntimeError(
            f"No se pudo escribir en Supabase ({sb_msg}). Actualizá SUPABASE_KEY en .env y reintentá."
        )

    items = sorted(por_id.items())
    total = len(items)
    print(f"[Supabase] Subiendo {total:,} intervenciones corregidas...", flush=True)
    sess = requests.Session()
    headers = {
        "apikey": sb_key,
        "Authorization": f"Bearer {sb_key}",
        "Content-Type": "application/json",
        "Prefer": "return=minimal",
    }
    ok_cnt = 0
    err_cnt = 0
    for idx, (iid, txt) in enumerate(items, start=1):
        r = sess.patch(
            f"{sb_url}/rest/v1/intervenciones?id_intervencion=eq.{iid}",
            headers=headers,
            json={"texto_canonico": txt},
            timeout=15,
        )
        if r.status_code in (200, 204):
            ok_cnt += 1
        else:
            err_cnt += 1
            print(f"    [!] Error subiendo ID={iid}: HTTP {r.status_code} {r.text[:120]}", flush=True)
        if idx % 25 == 0 or idx == total:
            pct = (idx / total) * 100.0
            print(f"    [Subida DB] ID={iid} | {idx:,}/{total:,} ({pct:.1f}%) | OK={ok_cnt:,} | Err={err_cnt}", flush=True)
    sess.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Curador integral de intervenciones (1929–1939)")
    parser.add_argument("--preparar", action="store_true", help="Ejecuta respaldo + Etapas A, B y C")
    parser.add_argument("--repulir-ac", action="store_true", help="Re-aplica A+C preservando Etapa B")
    parser.add_argument("--sync-desde-supabase", action="store_true", help="Sincroniza desde Supabase en vivo")
    parser.add_argument("--solo-pdfs-locales", action="store_true", help="En Etapa B usa solo PDFs del workspace")
    parser.add_argument("--qwen", action="store_true", help="Ejecuta Etapa D con las 7 claves Groq Qwen")
    parser.add_argument("--max-tier", type=int, default=2, help="1=Mod+Alta, 2=Solo Alta severidad")
    parser.add_argument("--limite-qwen", type=int, default=None, help="Tope opcional de filas para prueba")
    parser.add_argument(
        "--max-minutos",
        type=float,
        default=None,
        help="Límite opcional de reloj en minutos para --qwen (sin especificar = hasta completar o agotar cuota)",
    )
    parser.add_argument(
        "--priorizar-estructurales",
        action="store_true",
        help="Ordena por anomalía estructural primero en vez de orden ascendente de id_intervencion",
    )
    parser.add_argument("--subir-a-supabase", action="store_true", help="Sube curacion_qwen_patches.jsonl a Supabase")
    parser.add_argument("--exportar-sql", action="store_true", help="Genera lotes SQL y estado final")
    parser.add_argument("--actualizar-cache", action="store_true", help="Refresca el cache .pkl.gz local")
    args = parser.parse_args()

    if args.preparar:
        ejecutar_preparar(solo_pdfs_locales=args.solo_pdfs_locales)
    if args.repulir_ac:
        repulir_ac_sobre_post_abc()
    if args.sync_desde_supabase and not args.actualizar_cache:
        sync_post_abc_desde_supabase()
    if args.qwen:
        try:
            asyncio.run(
                ejecutar_etapa_d_qwen(
                    max_tier=args.max_tier,
                    limite_filas=args.limite_qwen,
                    max_minutos=args.max_minutos,
                    priorizar_estructurales=args.priorizar_estructurales,
                )
            )
        except KeyboardInterrupt:
            print(f"\n[*] Ejecución interrumpida por usuario. Progreso guardado en {CHECKPOINT_QWEN_PATH}", flush=True)
    if args.subir_a_supabase:
        subir_patches_a_supabase()
    if args.exportar_sql:
        ejecutar_exportar_sql()
    if args.actualizar_cache:
        actualizar_cache_local(desde_supabase=args.sync_desde_supabase)
