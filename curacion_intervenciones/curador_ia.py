#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Curador lingüístico de intervenciones legislativas (1929–1939) con Qwen sobre Groq.

Usa todas las claves `QWEN_API_KEY_1..N` en paralelo mediante `AsyncQwenGroqPool`
(`qwen/qwen3.8-27b` con `reasoning_effort="none"`). Corrige errores de OCR, puntuación
y ortografía sobre `texto_canonico` sin modernizar el vocabulario parlamentario de la época,
y segmenta en bloques los discursos extensos para no omitir ninguna intervención larga.
"""

import asyncio
import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
DIR_DB = ROOT_DIR / "base_de_datos"
if str(DIR_DB) not in sys.path:
    sys.path.insert(0, str(DIR_DB))

from curacion_intervenciones.groq_qwen_pool import AsyncQwenGroqPool, QuotaExhaustedError

load_dotenv(ROOT_DIR / ".env")
load_dotenv()

CONCURRENCIA = 7
LOTE_ACTUALIZACION = 100
MAX_PALABRAS_BLOQUE = 1050

INSTRUCCIONES_PALEOGRAFIA_1930 = """Eres un paleógrafo y lingüista experto en los Diarios de Sesiones del Congreso Nacional Argentino (1929–1939).
Tu tarea es corregir únicamente errores de OCR, escaneo, ortografía accidental y separación de líneas en la intervención parlamentaria que recibirás, manteniendo absoluta fidelidad histórica.

REGLAS ESTRICTAS:
1. ORTOGRAFÍA Y OCR:
   - Corrige letras confundidas por el escáner (ej.: 'Cánara' -> 'Cámara', 'lcy' -> 'ley', 'quo' -> 'que', 'do la' -> 'de la', 'ele' -> 'de', 'cl' -> 'el', 'paTa' -> 'para', 'Genoral' -> 'General', 'añrmativa' -> 'afirmativa', 'númoro' -> 'número', 'Tin' -> 'un', 'Sofior'/'Soñor' -> 'Señor', 'oficia]' -> 'oficial').
   - Une palabras partidas por guion al final de línea y elimina símbolos basura (^, *, •, ~, ¬, |, \\, corchetes sueltos).
   - Repara espacios erráticos alrededor de signos de puntuación y puntos indebidos tras palabras funcionales ('qué. probabilidades' -> 'qué probabilidades').
2. ESTRUCTURA NO DISCURSIVA:
   - Si dentro del fragmento quedaron cornisas o encabezados de página ('CONGRESO NACIONAL', 'CÁMARA DE DIPUTADOS/SENADORES', 'Reunión núm. ...'), títulos de sección sueltos en mayúsculas, notas al pie ('(1) Véase pág...'), tablas numéricas/presupuestarias o anexos ('LEYES SANCIONADAS', 'NOMENCLÁTOR', 'INSERCIÓN SOLICITADA', 'ASUNTOS ENTRADOS', 'RAMÓN COLUMBA'), o lecturas literales de despachos ('PROYECTO DE LEY', 'Vuestra Comisión...', '—Se lee: ...'), elimínalos conservando intacto lo que dijo el legislador.
   - Si TODO el texto recibido es exclusivamente anexo, índice, tabla o lectura de despacho sin palabras reales de un orador, responde exactamente: <<<ELIMINAR>>>
3. FIDELIDAD HISTÓRICA (PROHIBIDO MODERNIZAR):
   - Conserva el vocabulario, la retórica, los giros formales ('Vuestra Honorabilidad', 'Honorable Cámara', 'quorum', etc.), la acentuación y grafías legítimas de 1930 cuando ya estén bien escritas ('fué', 'dió', 'vió', 'éste', 'sólo', etc.), los nombres propios, los números de leyes y las cifras económicas exactamente como corresponden al español parlamentario de 1929–1939.
4. SALIDA LIMPIA:
   - NO resumas, NO parafrasees y NO inventes contenido.
   - Devuelve ÚNICAMENTE el texto corregido en español plano (o <<<ELIMINAR>>>), sin comentarios ni bloques markdown."""


def es_delirio(texto: str) -> bool:
    """Detecta bucles repetitivos o degradación alucinatoria en salidas de LLM."""
    if not texto:
        return False
    palabras = texto.lower().split()
    total = len(palabras)
    if total < 15:
        return False
    ratio_riqueza = len(set(palabras)) / total
    if total > 35 and ratio_riqueza < 0.22:
        return True
    if re.search(r"(\b\w+(?:\s+\w+){0,2}\b)(?:\s+\1){4,}", texto, re.IGNORECASE):
        return True
    return False


def validar_salida_llm(original: str, corregido: str, permitir_eliminar: bool = True) -> Tuple[bool, str]:
    """Verifica que Qwen no haya alucinado, truncado sin motivo ni devuelto relleno conversacional."""
    if not corregido:
        return False, "vacio"
    txt = corregido.strip()
    if permitir_eliminar and txt == "<<<ELIMINAR>>>":
        return True, txt

    prefijos_malos = ("aquí tienes", "texto corregido:", "claro,", "```")
    if txt.lower().startswith(prefijos_malos):
        return False, "prefijo_conversacional"

    if es_delirio(txt):
        return False, "delirio_repetitivo"

    len_orig = max(len(original.split()), 1)
    len_new = len(txt.split())
    # Permitimos reducción fuerte solo si había bloques no discursivos obvios; si no, exigimos consistencia
    if len_orig >= 30 and len_new > len_orig * 1.35 + 15:
        return False, "inflacion_sospechosa"
    if len_orig >= 40 and len_new < len_orig * 0.45:
        tiene_ruido_estructural = bool(
            re.search(
                r"(CONGRESO NACIONAL|LEYES SANCIONADAS|NOMENCL[AÁ]TOR|INSERCI[OÓ]N|ASUNTOS ENTRADOS|PROYECTO DE LEY|Vuestra Comisi[oó]n)",
                original,
                re.IGNORECASE,
            )
        )
        if not tiene_ruido_estructural:
            return False, "truncamiento_sospechoso"

    return True, txt


def dividir_en_bloques_oracion(texto: str, max_palabras: int = MAX_PALABRAS_BLOQUE) -> List[str]:
    """Divide discursos extensos en bloques coherentes sin superar el límite seguro de TPM por clave."""
    palabras = texto.split()
    if len(palabras) <= max_palabras:
        return [texto]

    oraciones = re.split(r"(?<=[\.\?\!…])\s+|\n+", texto)
    bloques: List[str] = []
    actual: List[str] = []
    cont_pal = 0

    for orac in oraciones:
        orac = orac.strip()
        if not orac:
            continue
        n_orac = len(orac.split())
        if n_orac > max_palabras:
            # Oración larguísima sin punto: partimos por palabras
            if actual:
                bloques.append(" ".join(actual))
                actual, cont_pal = [], 0
            pals_o = orac.split()
            for i in range(0, len(pals_o), max_palabras):
                bloques.append(" ".join(pals_o[i : i + max_palabras]))
            continue

        if cont_pal + n_orac > max_palabras and actual:
            bloques.append(" ".join(actual))
            actual = [orac]
            cont_pal = n_orac
        else:
            actual.append(orac)
            cont_pal += n_orac

    if actual:
        bloques.append(" ".join(actual))
    return bloques


async def curar_texto_con_pool(pool: AsyncQwenGroqPool, texto: str) -> Tuple[Optional[str], str]:
    """Curación completa (en un paso o por bloques) de una intervención individual."""
    if not texto or len(texto.strip()) < 3:
        return None, "OMITIDO_VACIO"

    bloques = dividir_en_bloques_oracion(texto, max_palabras=MAX_PALABRAS_BLOQUE)
    partes_limpias: List[str] = []

    for idx, bloque in enumerate(bloques):
        pal_b = len(bloque.split())
        est_tokens = int(pal_b * 3.2) + 450
        max_tok_out = min(4000, max(256, int(pal_b * 1.9) + 180))

        mensajes = [
            {"role": "system", "content": INSTRUCCIONES_PALEOGRAFIA_1930},
            {"role": "user", "content": bloque},
        ]
        try:
            salida, _ = await pool.chat(
                mensajes,
                max_tokens=max_tok_out,
                temperature=0.0,
                estimated_tokens=est_tokens,
            )
        except QuotaExhaustedError:
            raise
        except Exception as e:
            return None, f"ERROR_API: {e}"

        ok, res = validar_salida_llm(bloque, salida, permitir_eliminar=True)
        if not ok:
            return None, f"RECHAZADO_{res}_B{idx}"
        if res != "<<<ELIMINAR>>>":
            partes_limpias.append(res)

    if not partes_limpias:
        return "<<<ELIMINAR>>>", "ELIMINAR"
    return "\n\n".join(partes_limpias).strip(), "EXITO"


async def curar_base_qwen(desde_id: int = 0, limite_total: Optional[int] = None):
    """Recorre `public.intervenciones.texto_canonico` usando todas las claves Groq disponibles."""
    from database_connection import supabase

    pool = AsyncQwenGroqPool()
    print(f"[*] {pool.resumen()}")

    ultimo_id = desde_id
    procesados_totales = 0
    semaforo = asyncio.Semaphore(CONCURRENCIA)

    async def _procesar_fila(row):
        async with semaforo:
            id_int = row["id_intervencion"]
            txt = row.get("texto_canonico") or ""
            nuevo, estado = await curar_texto_con_pool(pool, txt)
            return id_int, txt, nuevo, estado

    try:
        while True:
            if limite_total is not None and procesados_totales >= limite_total:
                break

            resp = (
                supabase.table("intervenciones")
                .select("id_intervencion, texto_canonico")
                .gt("id_intervencion", ultimo_id)
                .order("id_intervencion")
                .limit(LOTE_ACTUALIZACION)
                .execute()
            )
            lote = resp.data or []
            if not lote:
                print(f"\n[✓] Proceso finalizado. Intervenciones actualizadas: {procesados_totales}")
                break

            for r in lote:
                ultimo_id = max(ultimo_id, r["id_intervencion"])

            tareas = [_procesar_fila(r) for r in lote]
            for fut in asyncio.as_completed(tareas):
                id_int, orig, nuevo, estado = await fut
                if estado == "EXITO" and nuevo and nuevo != orig:
                    await asyncio.to_thread(
                        lambda i=id_int, t=nuevo: supabase.table("intervenciones")
                        .update({"texto_canonico": t})
                        .eq("id_intervencion", i)
                        .execute()
                    )
                    procesados_totales += 1
                    print(f" [✓] ID {id_int} -> Actualizado")
                elif estado == "ELIMINAR":
                    await asyncio.to_thread(
                        lambda i=id_int: supabase.table("intervenciones")
                        .delete()
                        .eq("id_intervencion", i)
                        .execute()
                    )
                    procesados_totales += 1
                    print(f" [-] ID {id_int} -> Eliminado (puro anexo/ruido)")
    finally:
        await pool.close()


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(curar_base_qwen())
