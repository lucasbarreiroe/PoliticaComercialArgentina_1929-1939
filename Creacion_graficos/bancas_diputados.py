#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Este módulo maneja la distribución histórica de bancas y la normalización de texto
para todos los gráficos del proyecto.

¿Por qué es importante ponderar por bancas?
En la década de 1930, Buenos Aires y Capital Federal concentraban casi la mitad
de los diputados (42 y 32 de 158). Si solo contamos palabras o intervenciones en bruto,
la voz de esas dos provincias tapa completamente al resto del país.
Al dividir las métricas por la cantidad de bancas de cada provincia (per cápita por legislador),
podemos ver con claridad qué provincias del interior le dedicaron más energía relativa
a discutir el tratado Roca-Runciman, las leyes de carnes o las juntas de granos y vinos.

En el Senado la cuenta es más simple: cada provincia y la Capital tenían 2 senadores (30 bancas en total).
"""

import os
import re
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple
import pandas as pd

# Distribución histórica oficial de bancas en la Cámara de Diputados (1929-1939)
BANCAS_DIPUTADOS_HISTORICAS: Dict[str, int] = {
    'Buenos Aires': 42,
    'Capital Federal': 32,
    'Ciudad Autónoma de Buenos Aires': 32,
    'CABA': 32,
    'Santa Fe': 19,
    'Córdoba': 15,
    'Cordoba': 15,
    'Entre Ríos': 9,
    'Entre Rios': 9,
    'Corrientes': 7,
    'Tucumán': 7,
    'Tucuman': 7,
    'Mendoza': 6,
    'Santiago del Estero': 6,
    'Salta': 3,
    'San Juan': 3,
    'San Luis': 3,
    'Catamarca': 2,
    'La Rioja': 2,
    'Jujuy': 2
}

TOTAL_BANCAS_DIPUTADOS: int = 158
BANCAS_SENADORES_POR_PROVINCIA: int = 2
TOTAL_BANCAS_SENADORES: int = 30

# Mapeo canónico para compatibilidad con GeoJSON IGN y consistencia general
MAPEO_PROVINCIAS_CANONICO: Dict[str, str] = {
    'CABA': 'Ciudad Autónoma de Buenos Aires',
    'Cdad. Autónoma de Bs. As.': 'Ciudad Autónoma de Buenos Aires',
    'Capital Federal': 'Ciudad Autónoma de Buenos Aires',
    'RíoNegro': 'Río Negro',
    'Rio Negro': 'Río Negro',
    'Stgo. del Estero': 'Santiago del Estero',
    'Santiago Del Estero': 'Santiago del Estero',
    'T. del Fuego': 'Tierra del Fuego, Antártida e Islas del Atlántico Sur',
    'Tucuman': 'Tucumán',
    'Entre Rios': 'Entre Ríos',
    'Cordoba': 'Córdoba'
}

PATRONES_TRAMITE = [
    r"se va a votar", r"se votará", r"resulta afirmativa", r"resulta negativa",
    r"queda levantada la sesión", r"queda abierta la sesión", r"se lee el artículo",
    r"tiene la palabra", r"leyendo:", r"queda aprobado", r"a la comisión de",
    r"votan \d+ señores diputados", r"se va a dar cuenta", r"concederá la palabra",
    r"orden del día", r"cuarto intermedio", r"asentimiento", r"se va a leer",
    r"mándela a la papelera", r"prosecretario", r"secretario", r"comuníquese al poder ejecutivo",
    r"dios guarde a vuestra honorabilidad", r"goce de dieta, la licencia",
    r"no haciéndose observación", r"nada en discusión", r"el texto proporcionado está vacío"
]

# Expresiones precompiladas para normalización intrínseca de búsqueda y corpus
_RE_MILES_PUNTO = re.compile(r"(?<=\d)\.(?=\d{3}\b)")
_RE_SIGLAS_PUNTOS = re.compile(r"\b([a-z])\s*\.\s*([a-z])(?:\s*\.\s*([a-z]))?(?:\s*\.\s*([a-z]))?(?:\s*\.\s*([a-z]))?\.?")
_RE_LEY_PREFIJO = re.compile(r"\bley\s+(?:n[°ºo\.]*|nro\.?|num\.?|numero)\s*(?=\d)")
_RE_NO_ALFANUM = re.compile(r"[^a-z0-9\s]+")
_RE_ESPACIOS = re.compile(r"\s+")


def normalizar_texto_busqueda(texto: Optional[str]) -> str:
    """
    Normaliza intrínsecamente tanto las palabras buscadas como el texto de las intervenciones:
    1. Pasa a minúsculas.
    2. Elimina tildes y diacríticos Unicode (á->a, é->e, í->i, ó->o, ú->u, ü->u, ñ->n).
    3. Unifica números con punto de miles (ej. '11.693' -> '11693').
    4. Unifica siglas con puntos o barras (ej. 'U.C.R.' o 'U. C. R.' -> 'ucr', 'Y.P.F.' -> 'ypf').
    5. Homologa referencias a leyes ('ley n° 11.693', 'ley numero 11693' -> 'ley 11693').
    6. Reemplaza puntos, barras (/), guiones (-, –, —) y signos de puntuación por espacios simples.
    """
    if not texto or pd.isna(texto):
        return ""
    s = str(texto).lower().strip()
    if not s:
        return ""

    # Eliminar diacríticos Unicode (NFD)
    s = "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn"
    )

    # Colapsar puntos de miles en números (ej. 11.693 -> 11693)
    s = _RE_MILES_PUNTO.sub("", s)

    def _unir_sigla(m):
        return "".join(g for g in m.groups() if g)

    s = _RE_SIGLAS_PUNTOS.sub(_unir_sigla, s)

    s = _RE_LEY_PREFIJO.sub("ley ", s)

    s = _RE_NO_ALFANUM.sub(" ", s)
    return _RE_ESPACIOS.sub(" ", s).strip()


def construir_patron_termino_normalizado(termino_norm: str, permitir_plural: bool = True) -> re.Pattern:
    """
    Construye una expresión regular sobre texto ya normalizado por `normalizar_texto_busqueda`.
    Permite coincidencias exactas de palabra/frase e incluye plurales regulares ('s'/'es')
    para sustantivos y adjetivos de 4 o más letras.
    """
    tokens = [t for t in termino_norm.split() if t]
    if not tokens:
        return re.compile(r"^\b$")

    partes_regex = []
    for tok in tokens:
        esc = re.escape(tok)
        if permitir_plural and len(tok) >= 4 and tok.isalpha() and not tok.endswith("s"):
            partes_regex.append(rf"{esc}(?:s|es)?")
        else:
            partes_regex.append(esc)

    patron_str = r"\b" + r"\s+".join(partes_regex) + r"\b"
    return re.compile(patron_str)


def normalizar_provincia(nombre: Optional[str], para_geojson: bool = False) -> str:
    """Homologa nombres de provincias resolviendo variaciones ortográficas y CABA."""
    if not nombre or pd.isna(nombre):
        return "No Identificada"
    nom = str(nombre).strip()
    if nom in MAPEO_PROVINCIAS_CANONICO:
        nom = MAPEO_PROVINCIAS_CANONICO[nom]
    if not para_geojson and nom == 'Ciudad Autónoma de Buenos Aires':
        return 'Capital Federal'
    return nom


def obtener_bancas_diputados(provincia: str) -> int:
    """Devuelve las bancas históricas de diputados para una provincia (1929-1939)."""
    prov_limpia = str(provincia).strip()
    if prov_limpia in BANCAS_DIPUTADOS_HISTORICAS:
        return BANCAS_DIPUTADOS_HISTORICAS[prov_limpia]
    prov_norm = normalizar_provincia(prov_limpia, para_geojson=False)
    return BANCAS_DIPUTADOS_HISTORICAS.get(prov_norm, 1)


def clasificar_intervencion_tramite(texto: str, partido: str) -> str:
    """Clasifica si una intervención es meramente de trámite procedimental de mesa."""
    t_lower = str(texto).lower()
    if partido not in ["No Identificado", "NO IDENTIFICADO / FUNCIONARIO"]:
        return partido
    for p in PATRONES_TRAMITE:
        if re.search(p, t_lower):
            return "Trámite"
    return "No Identificado (Real)"


# Catálogo de denominaciones oficiales verificadas (InfoLeg / Diarios de Sesiones BCN)
# Evita arrastres de columnas vecinas en los índices PDF y unifica nombres históricos
CATALOGO_CANONICO_LEYES: Dict[str, str] = {
    "428": "Ley N° 428 (1870) — Ley de Contabilidad y Organización de la Contaduría General de la Nación",
    "1260": "Ley N° 1.260 (1882) — Ley Orgánica de la Municipalidad de la Capital Federal",
    "1420": "Ley N° 1.420 (1884) — Educación Común, Gratuita y Obligatoria",
    "1532": "Ley N° 1.532 (1884) — Organización de los Territorios Nacionales",
    "1893": "Ley N° 1.893 (1886) — Organización de los Tribunales de la Capital Federal",
    "2714": "Ley N° 2.714 (1890) — Caducidad de Iniciativas Parlamentarias (Ley Olmedo)",
    "2873": "Ley N° 2.873 (1891) — Régimen General de los Ferrocarriles Nacionales",
    "3195": "Ley N° 3.195 (1894) — Régimen de Pensiones Graciables y Civiles",
    "3708": "Ley N° 3.708 (1898) — Extinción de la Langosta",
    "3871": "Ley N° 3.871 (1899) — Ley de Conversión Monetaria",
    "4144": "Ley N° 4.144 (1902) — Residencia de Extranjeros",
    "4167": "Ley N° 4.167 (1902) — Régimen de Venta y Arrendamiento de Tierras Fiscales",
    "4349": "Ley N° 4.349 (1904) — Creación de la Caja Nacional de Jubilaciones y Pensiones Civiles",
    "4507": "Ley N° 4.507 (1904) — Carta Orgánica del Banco de la Nación Argentina",
    "4707": "Ley N° 4.707 (1905) — Ley Orgánica Militar del Ejército",
    "4874": "Ley N° 4.874 (1905) — Creación de Escuelas Primarias Nacionales en Provincias (Ley Láinez)",
    "5315": "Ley N° 5.315 (1907) — Régimen de Concesiones Ferroviarias (Ley Mitre)",
    "6026": "Ley N° 6.026 (1908) — Creación del Policlínico José de San Martín",
    "6546": "Ley N° 6.546 (1909) — Aprovechamiento de Aguas y Obras de Irrigación Nacionales",
    "8172": "Ley N° 8.172 (1911) — Carta Orgánica del Banco Hipotecario Nacional",
    "8871": "Ley N° 8.871 (1912) — Elecciones Nacionales: Voto Secreto y Obligatorio (Ley Sáenz Peña)",
    "9643": "Ley N° 9.643 (1914) — Régimen de Certificados de Depósito y Warrants Agrícolas",
    "9675": "Ley N° 9.675 (1915) — Ley de Cuadros y Ascensos del Ejército",
    "9688": "Ley N° 9.688 (1915) — Responsabilidad por Accidentes del Trabajo y Enfermedades Profesionales",
    "10240": "Ley N° 10.240 (1917) — Régimen de Elecciones Municipales",
    "10273": "Ley N° 10.273 (1917) — Reforma del Código de Minería (Canon Minero)",
    "10285": "Ley N° 10.285 (1917) — Régimen de Obras Públicas y Contabilidad (Ley Demarchi)",
    "10349": "Ley N° 10.349 (1918) — Impuesto a la Exportación de Productos Agropecuarios",
    "10650": "Ley N° 10.650 (1919) — Caja Nacional de Jubilaciones y Pensiones de Empleados Ferroviarios",
    "10998": "Ley N° 10.998 (1919) — Construcción de Obras Sanitarias y Provisión de Agua en la República",
    "11110": "Ley N° 11.110 (1921) — Caja Nacional de Jubilaciones de Empresas Particulares de Servicios Públicos",
    "11170": "Ley N° 11.170 (1921) — Régimen de Arrendamientos Agrícolas",
    "11210": "Ley N° 11.210 (1923) — Represión de la Especulación y Monopolios (Trusts)",
    "11226": "Ley N° 11.226 (1923) — Contralor del Comercio de Carnes",
    "11227": "Ley N° 11.227 (1923) — Fijación de Precios Mínimos y Máximos para la Carne",
    "11228": "Ley N° 11.228 (1923) — Régimen de Venta de Ganado al Peso Vivo",
    "11266": "Ley N° 11.266 (1923) — Adquisición de Armamentos y Renovación de Material del Ejército",
    "11275": "Ley N° 11.275 (1923) — Identificación de Mercaderías de Fabricación Nacional",
    "11281": "Ley N° 11.281 (1923) — Derechos de Aduana y Reforma de la Tarifa de Avalúos",
    "11287": "Ley N° 11.287 (1923) — Impuesto a la Transmisión Gratuita de Bienes",
    "11288": "Ley N° 11.288 (1923) — Impuesto de Patentes Comerciales e Industriales",
    "11289": "Ley N° 11.289 (1923) — Cajas de Previsión Social de la Marina Mercante e Industria",
    "11290": "Ley N° 11.290 (1923) — Ley de Impuesto de Sellos",
    "11293": "Ley N° 11.293 (1923) — Pensiones a Guerreros del Brasil, Paraguay y Expedicionarios al Desierto",
    "11359": "Ley N° 11.359 (1926) — Profilaxis y Tratamiento Obligatorio de la Lepra",
    "11387": "Ley N° 11.387 (1926) — Formación y Contralor del Registro Electoral",
    "11388": "Ley N° 11.388 (1926) — Régimen Legal de las Sociedades Cooperativas",
    "11544": "Ley N° 11.544 (1929) — Jornada Legal de Trabajo",
    "11584": "Ley N° 11.584 (1932) — Presupuesto General de la Nación y Emergencia Económica para 1932",
    "11588": "Ley N° 11.588 (1932) — Modificación de Derechos Aduaneros y Arancel Consular",
    "11591": "Ley N° 11.591 (1932) — Concesión de Pasajes para Trabajadores Desocupados",
    "11592": "Ley N° 11.592 (1932) — Impuesto a Espectáculos Deportivos y Construcción del Estadio Municipal",
    "11593": "Ley N° 11.593 (1932) — Emisión de Bonos de Pavimentación en la Capital Federal",
    "11627": "Ley N° 11.627 (1932) — Régimen de Arrendamientos Rurales y Agrícolas",
    "11631": "Ley N° 11.631 (1932) — Adhesión al Instituto Internacional del Frío",
    "11645": "Ley N° 11.645 (1932) — Régimen Legal de las Sociedades de Responsabilidad Limitada",
    "11658": "Ley N° 11.658 (1932) — Creación de la Dirección Nacional de Vialidad (Ley Nacional de Vialidad)",
    "11668": "Ley N° 11.668 (1932) — Ley Orgánica de Yacimientos Petrolíferos Fiscales (YPF)",
    "11671": "Ley N° 11.671 (1932) — Presupuesto General de la Nación para 1933",
    "11672": "Ley N° 11.672 (1932) — Ley Complementaria Permanente de Presupuesto",
    "11675": "Ley N° 11.675 (1932) — Régimen sobre Elaboración y Comercio de Vinagres",
    "11680": "Ley N° 11.680 (1932) — Modificación de la Ley de Papel Sellado",
    "11681": "Ley N° 11.681 (1932) — Prórroga del Adicional Aduanero del 10% (Modificación Ley N° 11.588)",
    "11682": "Ley N° 11.682 (1932) — Impuesto a los Réditos",
    "11683": "Ley N° 11.683 (1932) — Procedimiento para la Aplicación y Percepción del Impuesto a los Réditos",
    "11684": "Ley N° 11.684 (1933) — Creación de la Sección de Crédito Agrario en el Banco de la Nación",
    "11693": "Ley N° 11.693 (1933) — Aprobación del Convenio de Londres y Protocolo Adicional (Pacto Roca-Runciman)",
    "11714": "Ley N° 11.714 (1933) — Obras de Desagües Pluviales en la Capital Federal",
    "11718": "Ley N° 11.718 (1933) — Modificación de Plazos y Disposiciones del Código de Comercio",
    "11719": "Ley N° 11.719 (1933) — Ley Nacional de Quiebras",
    "11720": "Ley N° 11.720 (1933) — Moratoria y Suspensión de Comisiones del Banco Hipotecario Nacional",
    "11721": "Ley N° 11.721 (1933) — Ayuda Financiera Federal a las Provincias",
    "11722": "Ley N° 11.722 (1933) — Adhesión al Pacto de la Sociedad de las Naciones",
    "11723": "Ley N° 11.723 (1933) — Régimen Legal de la Propiedad Intelectual",
    "11729": "Ley N° 11.729 (1933) — Reforma del Código de Comercio (Contrato de Trabajo e Indemnización)",
    "11739": "Ley N° 11.739 (1933) — Simultaneidad de Elecciones Municipales y Nacionales",
    "11741": "Ley N° 11.741 (1933) — Moratoria Hipotecaria y Reducción de Intereses",
    "11742": "Ley N° 11.742 (1933) — Creación de la Red General de Elevadores de Granos",
    "11747": "Ley N° 11.747 (1933) — Creación de la Junta Nacional de Carnes (Ley Nacional de Carnes)",
    "11752": "Ley N° 11.752 (1933) — Creación del Registro Nacional de Reincidencia y Estadística Criminal",
    "11757": "Ley N° 11.757 (1933) — Aclaratoria del Impuesto a los Réditos (Ley N° 11.682)",
    "11795": "Ley N° 11.795 (1933) — Creación de Juzgado Letrado en el Territorio Nacional de Río Negro",
    "11821": "Ley N° 11.821 (1933) — Presupuesto General de la Nación para 1934 y Régimen de Control de Cambios",
    "11822": "Ley N° 11.822 (1933) — Reajuste del Presupuesto General de la Nación para 1933",
    "11923": "Ley N° 11.923 (1934) — Reforma de la Caja Nacional de Jubilaciones y Pensiones Civiles (Ley N° 4.349)",
    "12106": "Ley N° 12.106 (1934) — Garantía Nacional a la Compañía Saladeril y Frigorífica de Concordia",
    "12134": "Ley N° 12.134 (1934) — Apertura y Pavimentación de la Avenida General Paz",
    "12137": "Ley N° 12.137 (1934) — Creación de la Junta Reguladora de Vinos",
    "12139": "Ley N° 12.139 (1934) — Unificación de Impuestos Internos Nacionales",
    "12140": "Ley N° 12.140 (1934) — Régimen de Tarifas y Servicios de Obras Sanitarias de la Nación",
    "12143": "Ley N° 12.143 (1934) — Impuesto a las Ventas",
    "12148": "Ley N° 12.148 (1934) — Régimen de Impuestos Internos sobre Alcoholes y Bebidas",
    "12150": "Ley N° 12.150 (1934) — Presupuesto General de la Nación para 1935",
    "12151": "Ley N° 12.151 (1934) — Modificación del Procedimiento del Impuesto a los Réditos (Ley N° 11.683)",
    "12155": "Ley N° 12.155 (1935) — Creación del Banco Central de la República Argentina (BCRA)",
    "12156": "Ley N° 12.156 (1935) — Ley de Bancos",
    "12157": "Ley N° 12.157 (1935) — Creación del Instituto Movilizador de Inversiones Bancarias",
    "12158": "Ley N° 12.158 (1935) — Reforma de la Carta Orgánica del Banco de la Nación Argentina (Ley N° 4.507)",
    "12159": "Ley N° 12.159 (1935) — Reforma de la Carta Orgánica del Banco Hipotecario Nacional (Ley N° 8.172)",
    "12160": "Ley N° 12.160 (1935) — Organización del Sistema Monetario, Bancario y Control de Cambios",
    "12161": "Ley N° 12.161 (1935) — Régimen Legal de las Minas de Petróleo e Hidrocarburos Fluidos",
    "12194": "Ley N° 12.194 (1935) — Participación de Provincias Adheridas a la Unificación de Impuestos Internos",
    "12211": "Ley N° 12.211 (1935) — Convención Internacional sobre Tránsito de Aviones",
    "12236": "Ley N° 12.236 (1935) — Creación de la Comisión Reguladora de la Producción y Comercio de la Yerba Mate",
    "12237": "Ley N° 12.237 (1935) — Presupuesto General de la Nación para 1936 (Prórroga Ley N° 12.150)",
    "12253": "Ley N° 12.253 (1935) — Creación de la Comisión Nacional de Granos y Elevadores",
    "12311": "Ley N° 12.311 (1936) — Creación de la Corporación de Transportes de la Ciudad de Buenos Aires",
    "12314": "Ley N° 12.314 (1936) — Modificación del Impuesto a los Réditos (Desgravación y Mínimo no Imponible)",
    "12331": "Ley N° 12.331 (1936) — Profilaxis de Enfermedades Venéreas y Certificado Prenupcial",
    "12345": "Ley N° 12.345 (1936) — Presupuesto General de la Nación para 1937 y Disposiciones Aduaneras",
    "12346": "Ley N° 12.346 (1937) — Creación de la Comisión Nacional de Coordinación de Transportes",
    "12355": "Ley N° 12.355 (1936) — Reforma de la Ley de la Junta Reguladora de Vinos (Ley N° 12.137)",
    "12360": "Ley N° 12.360 (1937) — Presupuesto General de la Nación para 1938",
    "12389": "Ley N° 12.389 (1938) — Modificación de la Ley de Crédito Agrario (Ley N° 11.684)",
    "12578": "Ley N° 12.578 (1938) — Presupuesto General de la Nación para 1939",
    "12591": "Ley N° 12.591 (1939) — Control de Precios Máximos y Abastecimiento",
}


def limpiar_etiqueta_ley(etiqueta: str) -> str:
    """
    Limpia y normaliza cualquier etiqueta de ley proveniente de la base de datos o caché:
    1. Quita el sufijo '(en sesión)' si estuviera presente para homologar el nombre canónico.
    2. Si el número de ley está en CATALOGO_CANONICO_LEYES, devuelve la denominación verificada.
    3. Si es otra ley, elimina arrastres de columnas del índice PDF ('Ley número...', 'INDICEDE...', etc.).
    """
    if not etiqueta or not str(etiqueta).strip():
        return "Debate general / Sin ley específica"
    s = str(etiqueta).strip()
    s = re.sub(r"\s*\(en\s+sesi[oó]n\)\s*$", "", s, flags=re.I).strip()
    if s.startswith("Debate general"):
        return "Debate general / Sin ley específica"

    # Extraer número de ley (ej. 'Ley N° 11.747 (1933)...' -> '11747')
    m = re.search(r"Ley\s+(?:N[°ºo\.]*\s*)?(\d{1,2}(?:\.\d{3})|\d{2,5})\b", s, flags=re.I)
    if m:
        num_limpio = m.group(1).replace(".", "")
        if num_limpio in CATALOGO_CANONICO_LEYES:
            return CATALOGO_CANONICO_LEYES[num_limpio]

    # Limpieza de arrastres de índice a doble columna para otras leyes
    s = re.sub(r"\.?\s*(?:Ley|Liey)\s+n[uú]m(?:ero|oro)?[\s\.\-—:]*\d*.*$", "", s, flags=re.I)
    s = re.sub(r"\.?\s*INDICEDE.*$", "", s, flags=re.I)
    s = re.sub(r"\.?\s*\(\d+\)\s*Vetada.*$", "", s, flags=re.I)
    s = re.sub(r"\.?\s*\(Vetada\).*$", "", s, flags=re.I)
    s = re.sub(r"\.?\s*SEPTIEMBRE.*$", "", s, flags=re.I)
    s = re.sub(r"\s*[\.•]+\s*[\.•\-J]+\s*.*$", "", s)
    s = re.sub(r"\s+", " ", s).strip(" .,;-—•")
    return s if s else "Debate general / Sin ley específica"


def _formatear_etiqueta_ley(ley_dict: dict, max_len: int = 95) -> str:
    """Genera una etiqueta legible y estandarizada para una ley del catálogo 3NF."""
    num = str(ley_dict.get("numero_ley") or "").strip()
    num_digits = num.replace(".", "")
    if num_digits in CATALOGO_CANONICO_LEYES:
        return CATALOGO_CANONICO_LEYES[num_digits]

    anio = ley_dict.get("anio_sancion")
    denom = str(ley_dict.get("denominacion") or "").strip()
    denom_limpia = re.sub(r"^Ley\s+Nacional\s+N[°º]\s*[\d\.]+\s*(?:\([^\)]+\))?\s*[:\-—]*\s*", "", denom, flags=re.I).strip()
    if not denom_limpia or denom_limpia.lower().startswith("sancion"):
        return f"Ley N° {num}" + (f" ({anio})" if anio else "")
    if len(denom_limpia) > max_len:
        denom_limpia = denom_limpia[:max_len - 1].rstrip() + "…"
    raw_lbl = f"Ley N° {num}" + (f" ({anio})" if anio else "") + f" — {denom_limpia}"
    return limpiar_etiqueta_ley(raw_lbl)


def formatear_etiqueta_sesion_unica(
    nro_reunion: Optional[object],
    tipo_sesion: Optional[str],
    camara: Optional[str],
    fecha_sesion: Optional[str],
    id_sesion: Optional[object] = None,
) -> str:
    """
    Construye una etiqueta unívoca y legible para cada sesión parlamentaria,
    combinando Reunión, Tipo de Sesión, Cámara y Fecha exacta.
    """
    tipo_str = str(tipo_sesion or "Ordinaria").strip()
    cam_str = str(camara or "Congreso").strip()
    fec_str = str(fecha_sesion or "").strip()
    if nro_reunion is not None and str(nro_reunion).strip() not in ("", "None", "nan"):
        try:
            nro_int = int(float(str(nro_reunion)))
            base = f"Reunión {nro_int} ({tipo_str})"
        except Exception:
            base = f"Reunión {nro_reunion} ({tipo_str})"
    elif id_sesion is not None:
        base = f"Sesión #{id_sesion} ({tipo_str})"
    else:
        base = f"Sesión ({tipo_str})"
    if fec_str and cam_str:
        return f"{base} · {cam_str} · {fec_str}"
    return base


# Leyes de trámite previsional/escolar/militar que no deben propagarse como ley de toda una sesión
# ni desplazar a las leyes económicas/comerciales cuando se debate política comercial
_LEYES_NO_PROPAGAR_SESION = {
    "1420", "1532", "1828", "1893", "1899", "2714", "3195", "3708", "4144", "4349",
    "4707", "4874", "8871", "9675", "9688", "10650", "10998", "11110", "11293",
    "11359", "11412", "11544", "11723", "11923", "12331"
}

_RX_CITA_LEY_NORM = re.compile(r"\bley(?:es)?\s+(?:numero\s+|n\s*)?(\d{3,5})\b")


def _detectar_leyes_tematicas_en_texto(txt_norm: str, anio: int, camara: str, fecha: str) -> List[str]:
    """
    Detecta qué ley o proyecto de ley se está tratando en una intervención a partir de su
    contenido normalizado y contexto temporal (fundamental cuando se debate el proyecto en
    el recinto antes de recibir su número definitivo de promulgación).
    Prioriza las leyes económicas, comerciales, cambiarias, bancarias y agropecuarias.
    """
    halladas: List[str] = []

    def _add(cod: str):
        lbl = CATALOGO_CANONICO_LEYES.get(cod)
        if lbl and lbl not in halladas:
            halladas.append(lbl)

    # 1. Identificación prioritaria por proyecto de ley / materia económica tratada en el discurso
    # Pacto Roca-Runciman / Convenio de Londres (Ley 11.693, sancionada en julio de 1933)
    if (
        "roca runciman" in txt_norm
        or "convenio de londres" in txt_norm
        or "tratado de londres" in txt_norm
        or "mision roca" in txt_norm
        or "ley 11693" in txt_norm
        or ("conferencia de ottawa" in txt_norm and anio in (1932, 1933))
        or ("chilled beef" in txt_norm and (fecha.startswith("1933-07") or anio in (1932, 1933)))
    ):
        _add("11693")

    # Junta Nacional de Carnes y CAP / Comercio de Carnes (Ley 11.747 y Ley 11.226)
    if (
        "junta nacional de carnes" in txt_norm
        or "junta de carnes" in txt_norm
        or "corporacion argentina de productores" in txt_norm
        or "corporacion de productores de carnes" in txt_norm
        or "ley 11747" in txt_norm
    ):
        _add("11747")
    elif ("frigorifico" in txt_norm or "chilled beef" in txt_norm):
        if "concordia" in txt_norm or "saladeril" in txt_norm or "12106" in txt_norm:
            _add("12106")
        elif anio >= 1933:
            _add("11747")
            if anio == 1935 and camara == "Senadores":
                _add("11226")
        else:
            _add("11226")

    # Banco Central y paquete de reformas financieras de 1935 (Leyes 12.155 a 12.160)
    if "banco central" in txt_norm or "bcra" in txt_norm or "ley 12155" in txt_norm:
        if anio >= 1934:
            _add("12155")
            if "control de cambios" in txt_norm or "instituto movilizador" in txt_norm or "monetaria" in txt_norm:
                _add("12160")
        else:
            _add("3871")

    if "instituto movilizador" in txt_norm or "ley 12157" in txt_norm:
        _add("12157")

    # Coordinación de Transportes (Leyes 12.311 y 12.346)
    if "coordinacion de transportes" in txt_norm or "corporacion de transportes" in txt_norm:
        _add("12311")
        if "nacional" in txt_norm or "ferrocarril" in txt_norm or anio >= 1936:
            _add("12346")

    # Control de Cambios y Divisas
    if "control de cambios" in txt_norm or "comision de control de cambios" in txt_norm or "comprar a quien nos compra" in txt_norm:
        if anio >= 1935:
            _add("12160")
        elif anio in (1933, 1934):
            _add("11821")
        elif anio <= 1932:
            _add("11672")

    # Granos y Elevadores (Leyes 11.742 y 12.253)
    if "elevadores de granos" in txt_norm or "junta reguladora de granos" in txt_norm or "comision nacional de granos" in txt_norm:
        if anio <= 1934:
            _add("11742")
        else:
            _add("12253")

    # Junta Reguladora de Vinos (Leyes 12.137 y 12.355)
    if "junta reguladora de vinos" in txt_norm or "junta de vinos" in txt_norm:
        _add("12137")
        if anio >= 1936:
            _add("12355")

    # Unificación de Impuestos Internos (Ley 12.139)
    if "unificacion de impuestos internos" in txt_norm:
        _add("12139")

    # Impuesto a los Réditos (Ley 11.682)
    if "impuesto a los reditos" in txt_norm:
        _add("11682")

    tiene_ley_economica = len(halladas) > 0

    # 2. Citas explícitas de números de ley en el propio discurso
    for m in _RX_CITA_LEY_NORM.finditer(txt_norm):
        cod = m.group(1)
        if cod in CATALOGO_CANONICO_LEYES:
            if tiene_ley_economica and cod in _LEYES_NO_PROPAGAR_SESION:
                continue
            _add(cod)

    return halladas


def reparar_y_enriquecer_leyes_y_sesiones(df: pd.DataFrame) -> Tuple[pd.DataFrame, bool]:
    """
    Verifica y repara la consistencia de fechas, etiquetas de sesión y leyes tratadas
    sobre el DataFrame de intervenciones:
    1. Corrige el año 1932 en las sesiones ordinarias y extraordinarias del tomo CS_1930-1932.
    2. Genera `sesion_label` unívoca ('Reunión X (Tipo) · Cámara · Fecha') y `sesion_corta`.
    3. Limpia todas las denominaciones de leyes eliminando errores de índice a doble columna.
    4. Resuelve con precisión qué ley se está tratando en cada intervención combinando citas
       directas, proyectos de ley en tratamiento y propagación por cercanía de páginas (±6 págs.)
       dentro de la misma sesión, sin contaminar debates con leyes ajenas de otras páginas.
    """
    modificado = False

    # 1. Reparar fechas 1932 en CS_1930-1932
    if "codigo_tomo" in df.columns:
        mask_cs32 = (df["codigo_tomo"] == "CS_1930-1932") & (
            (df["id_sesion"] >= 432) | ((df["id_sesion"] == 15) & (df["nro_pagina"] >= 30))
        )
        if mask_cs32.any() and (df.loc[mask_cs32, "anio"] == 1930).any():
            df = df.copy()
            df.loc[mask_cs32, "fecha"] = df.loc[mask_cs32, "fecha"].astype(str).str.replace("^1930-", "1932-", regex=True)
            df.loc[mask_cs32, "fecha_sesion"] = df.loc[mask_cs32, "fecha"]
            df.loc[mask_cs32, "anio"] = 1932
            df["fecha_dt"] = pd.to_datetime(df["fecha"], errors="coerce")
            modificado = True

    # 2. Asegurar formato unívoco de sesion_label y sesion_corta
    muestra_ses = str(df["sesion_label"].iloc[0]) if len(df) > 0 else ""
    if "·" not in muestra_ses or "sesion_corta" not in df.columns or modificado:
        if not modificado:
            df = df.copy()
        ses_cortas = []
        ses_unicas = []
        for nro_r, t_ses, cam, fec, id_s in zip(
            df["numero_reunion"], df["tipo_sesion"], df["camara"], df["fecha_sesion"], df["id_sesion"]
        ):
            t_str = str(t_ses or "Ordinaria").strip()
            if nro_r is not None and str(nro_r).strip() not in ("", "None", "nan"):
                try:
                    corta = f"Reunión {int(float(str(nro_r)))} ({t_str})"
                except Exception:
                    corta = f"Reunión {nro_r} ({t_str})"
            else:
                corta = f"Sesión #{id_s} ({t_str})"
            ses_cortas.append(corta)
            ses_unicas.append(f"{corta} · {cam} · {fec}")
        df["sesion_corta"] = ses_cortas
        df["sesion_label"] = ses_unicas
        modificado = True

    # 3. Verificar si hay leyes con sangrado de OCR o si falta la versión depurada v3
    if df.attrs.get("leyes_verificadas_v3") is not True:
        if not modificado:
            df = df.copy()

        # Paso A: Determinar leyes directas y temáticas de cada fila
        n_rows = len(df)
        leyes_directas_por_fila: List[List[str]] = [[] for _ in range(n_rows)]

        textos_norm = df["texto_normalizado"].tolist()
        anios_list = df["anio"].tolist()
        camaras_list = df["camara"].tolist()
        fechas_list = df["fecha_sesion"].tolist()
        ley_tratada_orig = df["ley_tratada"].tolist()
        leyes_filtro_orig = df["leyes_filtro"].tolist()
        id_sesiones = df["id_sesion"].tolist()
        paginas = df["nro_pagina"].tolist()

        for i in range(n_rows):
            t_norm = str(textos_norm[i] or "")
            anio_i = int(anios_list[i])
            cam_i = str(camaras_list[i] or "")
            fec_i = str(fechas_list[i] or "")

            # Leyes detectadas por proyecto temático o cita directa en el propio discurso
            detectadas = _detectar_leyes_tematicas_en_texto(t_norm, anio_i, cam_i, fec_i)

            # Si no se detectó ninguna ley económica/temática directa, conservar las leyes originales limpias
            if not detectadas:
                orig_str = str(ley_tratada_orig[i] or "")
                es_en_sesion = orig_str.endswith("(en sesión)")
                if not es_en_sesion and not orig_str.startswith("Debate general"):
                    orig_list = leyes_filtro_orig[i] if isinstance(leyes_filtro_orig[i], list) else [orig_str]
                    for l_raw in orig_list:
                        l_clean = limpiar_etiqueta_ley(l_raw)
                        if l_clean and not l_clean.startswith("Debate general") and l_clean not in detectadas:
                            detectadas.append(l_clean)

            leyes_directas_por_fila[i] = detectadas

        # Agrupar índices por id_sesion para propagar leyes por cercanía de páginas (±6 páginas)
        indices_por_sesion: Dict[int, List[int]] = defaultdict(list)
        for i, id_s in enumerate(id_sesiones):
            indices_por_sesion[id_s].append(i)

        nuevas_ley_tratada: List[str] = [""] * n_rows
        nuevas_leyes_filtro: List[List[str]] = [[] for _ in range(n_rows)]

        for id_s, idxs in indices_por_sesion.items():
            # Contar leyes sustantivas en toda la sesión (excluyendo leyes de trámite escolar/previsional aisladas)
            conteo_sesion = Counter()
            for idx in idxs:
                for l_lbl in leyes_directas_por_fila[idx]:
                    m_num = re.search(r"Ley\s+N°\s*(\d{1,2}(?:\.\d{3})|\d{2,5})", l_lbl)
                    num_clean = m_num.group(1).replace(".", "") if m_num else ""
                    if num_clean not in _LEYES_NO_PROPAGAR_SESION:
                        conteo_sesion[l_lbl] += 1

            for idx in idxs:
                dir_i = leyes_directas_por_fila[idx]
                if dir_i:
                    nuevas_leyes_filtro[idx] = dir_i[:3]
                    nuevas_ley_tratada[idx] = " | ".join(dir_i[:2])
                    continue

                # Buscar en ventana de ±6 páginas dentro de la misma sesión
                pag_i = int(paginas[idx] or 1)
                cercanas = Counter()
                for j in idxs:
                    if j == idx or not leyes_directas_por_fila[j]:
                        continue
                    dist = abs(int(paginas[j] or 1) - pag_i)
                    if dist <= 6:
                        peso = 3 if dist <= 2 else 1
                        for l_lbl in leyes_directas_por_fila[j]:
                            m_num = re.search(r"Ley\s+N°\s*(\d{1,2}(?:\.\d{3})|\d{2,5})", l_lbl)
                            num_clean = m_num.group(1).replace(".", "") if m_num else ""
                            if num_clean not in _LEYES_NO_PROPAGAR_SESION or dist <= 1:
                                cercanas[l_lbl] += peso

                if cercanas:
                    top_cercana = [k for k, _ in cercanas.most_common(2)]
                    nuevas_leyes_filtro[idx] = [top_cercana[0]]
                    nuevas_ley_tratada[idx] = top_cercana[0]
                elif conteo_sesion:
                    top_ses = conteo_sesion.most_common(1)[0][0]
                    nuevas_leyes_filtro[idx] = [top_ses]
                    nuevas_ley_tratada[idx] = top_ses
                else:
                    orig_clean = limpiar_etiqueta_ley(ley_tratada_orig[idx])
                    m_num = re.search(r"Ley\s+N°\s*(\d{1,2}(?:\.\d{3})|\d{2,5})", orig_clean)
                    num_clean = m_num.group(1).replace(".", "") if m_num else ""
                    if orig_clean and not orig_clean.startswith("Debate general") and num_clean not in _LEYES_NO_PROPAGAR_SESION:
                        nuevas_leyes_filtro[idx] = [orig_clean]
                        nuevas_ley_tratada[idx] = orig_clean
                    else:
                        nuevas_leyes_filtro[idx] = ["Debate general / Sin ley específica"]
                        nuevas_ley_tratada[idx] = "Debate general / Sin ley específica"

        df["ley_tratada"] = nuevas_ley_tratada
        df["leyes_filtro"] = nuevas_leyes_filtro
        df.attrs["leyes_verificadas_v3"] = True
        modificado = True

    return df, modificado


def cargar_padron_parlamentarios_3nf(supabase_client) -> pd.DataFrame:
    """
    Reconstruye el padrón de legisladores directamente desde las tablas 3NF:
    personas + mandatos_legislativos + partidos_politicos + provincias.
    """
    personas = {
        p["id_persona"]: p
        for p in (supabase_client.table("personas").select("*").execute().data or [])
    }
    partidos = {
        pt["id_partido"]: pt
        for pt in (supabase_client.table("partidos_politicos").select("*").execute().data or [])
    }
    provincias = {
        pr["id_provincia"]: pr
        for pr in (supabase_client.table("provincias").select("*").execute().data or [])
    }
    mandatos = supabase_client.table("mandatos_legislativos").select("*").execute().data or []

    filas = []
    for m in mandatos:
        per = personas.get(m.get("id_persona"), {})
        pt = partidos.get(m.get("id_partido"), {})
        pr = provincias.get(m.get("id_provincia"), {})
        cargo_raw = str(m.get("cargo_especifico") or m.get("camara") or "Desconocido")
        rol_norm = "Diputado" if "Diputad" in cargo_raw else ("Senador" if "Senad" in cargo_raw else cargo_raw)
        filas.append({
            "id_parlamentario": m["id_mandato"],
            "id_persona": m.get("id_persona"),
            "nombre_apellido": per.get("nombre_completo") or "No Identificado",
            "rol": rol_norm,
            "partido_politico": pt.get("nombre_oficial") or "No Identificado",
            "coalicion_general": pt.get("coalicion_general") or "Sin Especificar",
            "distrito_provincia": pr.get("nombre") or "No Identificada",
            "anio_inicio": m.get("anio_inicio"),
            "anio_fin": m.get("anio_fin")
        })
    return pd.DataFrame(filas)


def _descargar_tabla_paginada(supabase_client, nombre_tabla: str, columnas: str, col_orden: str) -> list:
    """Descarga todos los registros de una tabla mediana en lotes de 1.000."""
    acumulado = []
    offset = 0
    while True:
        lote = (
            supabase_client.table(nombre_tabla)
            .select(columnas)
            .order(col_orden)
            .range(offset, offset + 999)
            .execute()
            .data
            or []
        )
        if not lote:
            break
        acumulado.extend(lote)
        if len(lote) < 1000:
            break
        offset += 1000
    return acumulado


def cargar_datos_intervenciones(
    supabase_client=None,
    ruta_cache: Optional[str] = None,
    forzar_recarga: bool = False
) -> pd.DataFrame:
    """
    Descarga o lee de caché local el conjunto completo de intervenciones parlamentarias (1929-1939)
    cruzando directamente las tablas base en 3NF de Supabase (sin vistas SQL):
    - intervenciones (incluyendo nro_pagina, id_sumario, texto_canonico)
    - sesiones (fecha_exacta, numero_reunion, tipo_sesion)
    - tomos_diarios_sesiones (codigo_tomo, archivo_pdf_origen, camara, anio_legislativo)
    - mandatos_legislativos + personas + partidos_politicos + provincias
    - leyes + intervenciones_leyes_mencionadas + iniciativas_legislativas (ley tratada en recinto/intervención)
    """
    if ruta_cache is None:
        directorio_actual = os.path.dirname(os.path.abspath(__file__))
        ruta_cache = os.path.join(directorio_actual, "cache_intervenciones_enriquecidas.pkl.gz")

    columnas_requeridas = {
        "id_intervencion", "fecha_sesion", "anio", "archivo_sesion", "nro_pagina",
        "sesion_label", "ley_tratada", "leyes_filtro", "texto_normalizado", "observaciones"
    }

    if not forzar_recarga and os.path.exists(ruta_cache):
        try:
            print(f"[+] Cargando datos desde caché local: '{ruta_cache}'...")
            df = pd.read_pickle(ruta_cache, compression='gzip')
            if columnas_requeridas.issubset(set(df.columns)):
                df, fue_modificado = reparar_y_enriquecer_leyes_y_sesiones(df)
                if fue_modificado:
                    try:
                        df.to_pickle(ruta_cache, compression='gzip')
                        print("    -> Caché local actualizado con denominaciones de leyes y sesiones verificadas.")
                    except Exception:
                        pass
                print(f"    -> {len(df)} registros enriquecidos cargados al instante.")
                return df
            print("[!] Actualizando caché local con las columnas de leyes, páginas y archivos...")
        except Exception as e:
            print(f"[!] Error leyendo caché ({e}). Re-descargando desde Supabase...")

    print("[+] Descargando las 13 tablas del corpus parlamentario desde Supabase...")

    # 1. Catálogos de Tomos, Sesiones, Personas, Partidos, Provincias, Mandatos
    tomos_map = {
        t["id_tomo"]: t
        for t in (supabase_client.table("tomos_diarios_sesiones").select("*").execute().data or [])
    }

    sesiones_lista = _descargar_tabla_paginada(
        supabase_client, "sesiones",
        "id_sesion, id_tomo, fecha_exacta, numero_reunion, tipo_sesion, observaciones",
        "id_sesion"
    )
    sesiones_map = {s["id_sesion"]: s for s in sesiones_lista}

    personas_map = {
        p["id_persona"]: p
        for p in (supabase_client.table("personas").select("id_persona, nombre_completo, notas_biograficas").execute().data or [])
    }
    partidos_map = {
        pt["id_partido"]: pt
        for pt in (supabase_client.table("partidos_politicos").select("id_partido, nombre_oficial, coalicion_general").execute().data or [])
    }
    provincias_map = {
        pr["id_provincia"]: pr
        for pr in (supabase_client.table("provincias").select("id_provincia, nombre").execute().data or [])
    }
    mandatos_map = {
        m["id_mandato"]: m
        for m in (
            supabase_client.table("mandatos_legislativos")
            .select("id_mandato, id_persona, camara, cargo_especifico, id_provincia, id_partido, observaciones")
            .execute()
            .data
            or []
        )
    }

    # 2. Catálogo de Leyes, Menciones Directas e Iniciativas por Sesión
    leyes_lista = _descargar_tabla_paginada(
        supabase_client, "leyes",
        "id_ley, numero_ley, anio_sancion, denominacion",
        "id_ley"
    )
    leyes_label_map = {l["id_ley"]: _formatear_etiqueta_ley(l) for l in leyes_lista}

    ilm_lista = _descargar_tabla_paginada(
        supabase_client, "intervenciones_leyes_mencionadas",
        "id_intervencion, id_ley",
        "id_intervencion"
    )
    interv_a_leyes: Dict[int, List[str]] = defaultdict(list)
    for row in ilm_lista:
        lbl = leyes_label_map.get(row["id_ley"])
        if lbl and lbl not in interv_a_leyes[row["id_intervencion"]]:
            interv_a_leyes[row["id_intervencion"]].append(lbl)

    iniciativas_lista = _descargar_tabla_paginada(
        supabase_client, "iniciativas_legislativas",
        "id_iniciativa, id_sesion, id_ley_sancionada, tipo_iniciativa, instancia_legislativa, titulo_iniciativa",
        "id_iniciativa"
    )
    sesion_iniciativas_ley = defaultdict(list)
    for ini in iniciativas_lista:
        id_ses = ini.get("id_sesion")
        id_ley = ini.get("id_ley_sancionada")
        if id_ses and id_ley and id_ley in leyes_label_map:
            sesion_iniciativas_ley[id_ses].append(leyes_label_map[id_ley])

    # Filtrar sesiones que son catálogos de fin de tomo (>10 leyes sancionadas juntas)
    sesion_leyes_recinto: Dict[int, List[str]] = {}
    for id_ses, lista_l in sesion_iniciativas_ley.items():
        unicas = list(dict.fromkeys(lista_l))
        if 1 <= len(unicas) <= 8:
            sesion_leyes_recinto[id_ses] = unicas

    # 3. Descarga paralela de las 64.636 intervenciones por rangos de clave primaria
    r_max = (
        supabase_client.table("intervenciones")
        .select("id_intervencion")
        .order("id_intervencion", desc=True)
        .limit(1)
        .execute()
        .data
    )
    max_id = int(r_max[0]["id_intervencion"]) if r_max else 65000
    rangos = [(inicio, min(inicio + 999, max_id)) for inicio in range(1, max_id + 1, 1000)]

    def _descargar_rango_intervenciones(rango_ids: Tuple[int, int]) -> list:
        ini_id, fin_id = rango_ids
        for intento in range(3):
            try:
                resp = (
                    supabase_client.table("intervenciones")
                    .select("id_intervencion, id_sesion, id_persona, id_mandato, id_sumario, nro_pagina, texto_canonico")
                    .gte("id_intervencion", ini_id)
                    .lte("id_intervencion", fin_id)
                    .order("id_intervencion")
                    .limit(1000)
                    .execute()
                )
                return resp.data or []
            except Exception:
                if intento == 2:
                    raise
        return []

    filas_crudas = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        futuros = {executor.submit(_descargar_rango_intervenciones, r): r for r in rangos}
        completados = 0
        for fut in as_completed(futuros):
            filas_crudas.extend(fut.result())
            completados += 1
            if completados % 15 == 0 or completados == len(rangos):
                print(f"  ... Descargados {len(filas_crudas):,d} / {max_id:,d} discursos desde Supabase 3NF...")

    filas_crudas.sort(key=lambda x: x["id_intervencion"])

    # Calcular leyes dominantes por sesión a partir de las menciones directas de sus intervenciones
    conteo_leyes_por_sesion: Dict[int, Counter] = defaultdict(Counter)
    for f in filas_crudas:
        id_int = f["id_intervencion"]
        id_ses = f.get("id_sesion")
        if id_ses and id_int in interv_a_leyes:
            for l_lbl in interv_a_leyes[id_int]:
                conteo_leyes_por_sesion[id_ses][l_lbl] += 1

    todas_las_filas = []
    for f in filas_crudas:
        id_int = f["id_intervencion"]
        id_ses = f.get("id_sesion")
        ses = sesiones_map.get(id_ses, {})
        tomo = tomos_map.get(ses.get("id_tomo"), {})
        mand = mandatos_map.get(f.get("id_mandato"), {})
        per = personas_map.get(f.get("id_persona") or mand.get("id_persona"), {})
        pt = partidos_map.get(mand.get("id_partido"), {})
        pr = provincias_map.get(mand.get("id_provincia"), {})

        anio_leg = tomo.get("anio_legislativo")
        fecha_ex = ses.get("fecha_exacta") or (f"{anio_leg}-01-01" if anio_leg else "1930-01-01")
        camara_str = tomo.get("camara") or mand.get("camara") or "Desconocida"
        codigo_tomo = tomo.get("codigo_tomo") or "S/D"
        archivo_pdf = tomo.get("archivo_pdf_origen") or (f"{codigo_tomo}.pdf" if codigo_tomo != "S/D" else "Sin archivo")
        nro_reunion = ses.get("numero_reunion")
        tipo_ses = ses.get("tipo_sesion") or "Ordinaria"
        sesion_lbl = f"Reunión {nro_reunion} ({tipo_ses})" if nro_reunion is not None else f"Sesión #{id_ses} ({tipo_ses})"

        rol_raw = str(mand.get("cargo_especifico") or "Desconocido")
        rol_norm = "Diputado" if "Diputad" in rol_raw else ("Senador" if "Senad" in rol_raw else rol_raw)
        texto_can = str(f.get("texto_canonico") or "").strip()
        if not texto_can or texto_can == "OMITIDO_POR_LARGO":
            continue

        # Determinación de la ley tratada (directa en la intervención o tratada en la sesión)
        leyes_dir = interv_a_leyes.get(id_int, [])
        if leyes_dir:
            ley_tratada_str = " | ".join(leyes_dir[:2])
            leyes_filtro_list = list(leyes_dir)
        else:
            leyes_ses = sesion_leyes_recinto.get(id_ses, [])
            if not leyes_ses and id_ses in conteo_leyes_por_sesion:
                leyes_ses = [k for k, _ in conteo_leyes_por_sesion[id_ses].most_common(2)]
            if leyes_ses:
                ley_tratada_str = f"{leyes_ses[0]} (en sesión)"
                leyes_filtro_list = [leyes_ses[0]]
            else:
                ley_tratada_str = "Debate general / Sin ley específica"
                leyes_filtro_list = ["Debate general / Sin ley específica"]

        todas_las_filas.append({
            "id_intervencion": id_int,
            "id_sesion": id_ses,
            "numero_reunion": nro_reunion,
            "tipo_sesion": tipo_ses,
            "sesion_label": sesion_lbl,
            "id_tomo": ses.get("id_tomo"),
            "codigo_tomo": codigo_tomo,
            "archivo_sesion": archivo_pdf,
            "nro_pagina": int(f.get("nro_pagina") or 1),
            "id_persona": f.get("id_persona"),
            "id_mandato": f.get("id_mandato"),
            "id_parlamentario": f.get("id_mandato") or f.get("id_persona"),
            "nombre_parl": per.get("nombre_completo") or "No Identificado",
            "fecha": fecha_ex,
            "fecha_sesion": fecha_ex,
            "camara": camara_str,
            "partido": pt.get("nombre_oficial") or "No Identificado",
            "coalicion": pt.get("coalicion_general") or "Sin Especificar",
            "observaciones": str(mand.get("observaciones") or "").strip(),
            "provincia_cruda": pr.get("nombre") or "No Identificada",
            "rol": rol_norm,
            "ley_tratada": ley_tratada_str,
            "leyes_filtro": leyes_filtro_list,
            "texto_canonico": texto_can,
            "texto_gemini": texto_can,
            "texto_limpio": texto_can,
            "texto_final": texto_can,
        })

    df = pd.DataFrame(todas_las_filas)
    print("[+] Normalizando intrínsecamente los textos de las intervenciones...")
    df["texto_normalizado"] = df["texto_final"].apply(normalizar_texto_busqueda)
    df["num_palabras"] = df["texto_final"].apply(lambda x: len(str(x).split()))

    # Fechas y años (1929-1939)
    df["fecha_dt"] = pd.to_datetime(df["fecha"], errors="coerce")
    df["anio"] = df["fecha_dt"].dt.year
    df = df.dropna(subset=["anio"])
    df["anio"] = df["anio"].astype(int)
    df = df[(df["anio"] >= 1929) & (df["anio"] <= 1939)]

    # Homologación de provincias
    df["provincia"] = df["provincia_cruda"].apply(lambda p: normalizar_provincia(p, para_geojson=False))
    df["provincia_geojson"] = df["provincia_cruda"].apply(lambda p: normalizar_provincia(p, para_geojson=True))

    # Filtrar trámite
    df["partido_limpio"] = df.apply(
        lambda r: clasificar_intervencion_tramite(r["texto_final"], r["partido"]), axis=1
    )

    df, _ = reparar_y_enriquecer_leyes_y_sesiones(df)

    try:
        os.makedirs(os.path.dirname(ruta_cache), exist_ok=True)
        df.to_pickle(ruta_cache, compression="gzip")
        print(f"[OK] Datos enriquecidos 3NF guardados en caché local: '{ruta_cache}'.")
    except Exception as e:
        print(f"[!] Aviso: No se pudo guardar caché ({e}).")

    return df


def calcular_metricas_provinciales_por_anio(
    df: pd.DataFrame,
    camara: str = 'Diputados',
    usar_nombres_geojson: bool = False
) -> pd.DataFrame:
    """
    Calcula para cada año y provincia:
    - Métricas brutas: intervenciones, palabras
    - Bancas institucionales (158 para Diputados, 2 c/u para Senado)
    - Métricas normalizadas per cápita: intervenciones por diputado, palabras por diputado
    - Participación porcentual bruta vs normalizada per cápita
    - Ratio de intensidad / sobrerrepresentación discursiva (% Voz Real / % Bancas)
    - Diputados activos que participaron efectivamente ese año
    """
    col_prov = 'provincia_geojson' if usar_nombres_geojson else 'provincia'

    if camara == 'Diputados':
        sub = df[(df['camara'] == 'Diputados') | (df['rol'] == 'Diputado')].copy()
        total_bancas_camara = TOTAL_BANCAS_DIPUTADOS
    elif camara == 'Senadores':
        sub = df[(df['camara'] == 'Senadores') | (df['rol'] == 'Senador')].copy()
        total_bancas_camara = TOTAL_BANCAS_SENADORES
    else:
        sub = df.copy()
        total_bancas_camara = TOTAL_BANCAS_DIPUTADOS + TOTAL_BANCAS_SENADORES

    sub = sub[~sub['partido_limpio'].isin(["Trámite", "No Identificado (Real)"])]
    sub = sub[sub[col_prov] != 'No Identificada']

    agrup = sub.groupby(['anio', col_prov]).agg(
        ints=('id_intervencion', 'count'),
        pals=('num_palabras', 'sum'),
        legisladores_activos=('id_parlamentario', 'nunique')
    ).reset_index()

    if camara == 'Diputados':
        agrup['bancas'] = agrup[col_prov].apply(obtener_bancas_diputados)
    elif camara == 'Senadores':
        agrup['bancas'] = BANCAS_SENADORES_POR_PROVINCIA
    else:
        agrup['bancas'] = agrup[col_prov].apply(lambda p: obtener_bancas_diputados(p) + 2)

    agrup['pct_bancas'] = (agrup['bancas'] / float(total_bancas_camara)) * 100.0

    agrup['ints_per_capita'] = (agrup['ints'] / agrup['bancas']).round(2)
    agrup['pals_per_capita'] = (agrup['pals'] / agrup['bancas']).round(1)

    agrup['ints_por_legislador_activo'] = (agrup['ints'] / agrup['legisladores_activos'].clip(lower=1)).round(2)
    agrup['pals_por_legislador_activo'] = (agrup['pals'] / agrup['legisladores_activos'].clip(lower=1)).round(1)

    totales_anio = agrup.groupby('anio').agg(
        tot_ints_anio=('ints', 'sum'),
        tot_pals_anio=('pals', 'sum'),
        tot_ints_pc_anio=('ints_per_capita', 'sum'),
        tot_pals_pc_anio=('pals_per_capita', 'sum')
    ).reset_index()

    agrup = pd.merge(agrup, totales_anio, on='anio')

    agrup['pct_ints_bruto'] = ((agrup['ints'] / agrup['tot_ints_anio']) * 100.0).round(2)
    agrup['pct_pals_bruto'] = ((agrup['pals'] / agrup['tot_pals_anio']) * 100.0).round(2)

    agrup['pct_ints_per_capita'] = ((agrup['ints_per_capita'] / agrup['tot_ints_pc_anio'].clip(lower=1e-6)) * 100.0).round(2)
    agrup['pct_pals_per_capita'] = ((agrup['pals_per_capita'] / agrup['tot_pals_pc_anio'].clip(lower=1e-6)) * 100.0).round(2)

    agrup['ratio_intensidad_ints'] = (agrup['pct_ints_bruto'] / agrup['pct_bancas'].clip(lower=1e-6)).round(2)
    agrup['ratio_intensidad_pals'] = (agrup['pct_pals_bruto'] / agrup['pct_bancas'].clip(lower=1e-6)).round(2)

    agrup = agrup.rename(columns={col_prov: 'provincia'})
    return agrup
