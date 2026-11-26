#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pool compartido de clientes Qwen / Groq con rotación inteligente de múltiples API keys.

Carga dinámicamente todas las claves configuradas en `.env` (`QWEN_API_KEY_1`..`N`,
`GROQ_API_KEY_*`), valida el modelo disponible en el proveedor y coordina los límites
por minuto y por día de cada cuenta mediante espera adaptativa y rotación automática.
"""

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI, OpenAI, RateLimitError, APIStatusError


ROOT_DIR = Path(__file__).resolve().parent.parent


class QuotaExhaustedError(RuntimeError):
    """Todas las API keys configuradas agotaron su cuota diaria."""


class DeadlineExceededError(QuotaExhaustedError):
    """Se alcanzó el límite de tiempo máximo configurado para la ejecución."""


def _natural_key_sort(nombre: str) -> Tuple[int, str]:
    """Ordena QWEN_API_KEY_1, _2, ..., _10 de forma numérica natural."""
    m = re.search(r"(\d+)$", nombre)
    return (int(m.group(1)) if m else 10**6, nombre)


def cargar_qwen_api_keys(env_path: Optional[Path] = None) -> List[str]:
    """
    Descubre todas las API keys válidas de Qwen/Groq en `.env` y variables de entorno.
    Acepta `QWEN_API_KEY_1..N`, `QWEN_API_KEY`, `GROQ_API_KEY_1..N` y `GROQ_API_KEY`.
    """
    ruta_env = env_path or (ROOT_DIR / ".env")
    if ruta_env.exists():
        load_dotenv(ruta_env, override=False)

    candidatas: List[Tuple[str, str]] = []
    for k, v in os.environ.items():
        ku = k.upper()
        if (
            ku == "QWEN_API_KEY"
            or ku.startswith("QWEN_API_KEY_")
            or ku == "GROQ_API_KEY"
            or ku.startswith("GROQ_API_KEY_")
        ):
            val = (v or "").strip().strip('"').strip("'")
            if not val:
                continue
            val_low = val.lower()
            if val_low.startswith("tu_api_key") or val_low.startswith("tu-"):
                continue
            candidatas.append((ku, val))

    candidatas.sort(key=lambda item: _natural_key_sort(item[0]))

    claves_unicas: List[str] = []
    vistas = set()
    for _, val in candidatas:
        if val not in vistas:
            vistas.add(val)
            claves_unicas.append(val)
    return claves_unicas


def limpiar_tags_think(texto: str) -> str:
    """Elimina cualquier bloque <think>...</think> residual si el modelo lo emitiera."""
    if not texto:
        return ""
    limpio = re.sub(r"<think>.*?</think>", "", texto, flags=re.DOTALL | re.IGNORECASE)
    return limpio.strip()


def resolver_config_qwen(
    api_keys: Optional[List[str]] = None,
    base_url: Optional[str] = None,
    modelo: Optional[str] = None,
    validar_en_servidor: bool = True,
) -> Tuple[str, str]:
    """
    Resuelve `base_url` y `model` coherentes con las claves cargadas.
    Si hay claves `gsk_...`, prioriza el endpoint de Groq (`https://api.groq.com/openai/v1`)
    y verifica el ID exacto del modelo Qwen en `models.list()` (ej. `qwen/qwen3.8-27b`).
    """
    ruta_env = ROOT_DIR / ".env"
    if ruta_env.exists():
        load_dotenv(ruta_env, override=False)

    keys = api_keys if api_keys is not None else cargar_qwen_api_keys(ruta_env)
    env_url = base_url or os.getenv("QWEN_BASE_URL") or ""
    env_model = modelo or os.getenv("QWEN_MODEL") or ""

    usa_groq = any(k.startswith("gsk_") for k in keys) or "groq.com" in env_url.lower()
    if usa_groq:
        url_final = env_url if "groq.com" in env_url.lower() else "https://api.groq.com/openai/v1"
        modelo_final = env_model or "qwen/qwen3.8-27b"
    else:
        url_final = env_url or "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        modelo_final = env_model or "qwen-plus"

    if validar_en_servidor and keys:
        try:
            cliente = OpenAI(api_key=keys[0], base_url=url_final, timeout=15.0)
            modelos_srv = [m.id for m in cliente.models.list().data]
            if modelos_srv and modelo_final not in modelos_srv:
                qwen_disponibles = [m for m in modelos_srv if "qwen" in m.lower()]
                if qwen_disponibles:
                    modelo_final = qwen_disponibles[0]
        except Exception:
            pass

    return url_final, modelo_final


def _parsear_duracion_segundos(valor: Optional[str]) -> float:
    """Convierte cadenas como '150ms', '12.5s', '4m19.2s', '1h2m3s' a segundos."""
    if not valor:
        return 0.0
    s = str(valor).strip().lower()
    if not s:
        return 0.0
    try:
        return float(s)
    except ValueError:
        pass
    total = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h)", s):
        n = float(num)
        if unit == "ms":
            total += n / 1000.0
        elif unit == "s":
            total += n
        elif unit == "m":
            total += n * 60.0
        elif unit == "h":
            total += n * 3600.0
    return total


@dataclass
class _KeySlot:
    indice: int
    cliente: AsyncOpenAI
    cooldown_until: float = 0.0
    daily_exhausted: bool = False
    remaining_tokens: Optional[int] = None
    remaining_requests: Optional[int] = None
    requests_ok: int = 0
    requests_429: int = 0
    tokens_used: int = 0
    last_otpm_log: float = 0.0
    out_window: List[Tuple[float, int]] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def otpm_disponible_en(self, ahora: float, est_out: int, limite_otpm: int = 4000) -> float:
        """Retorna 0.0 si la clave tiene margen OTPM suficiente o segundos a esperar si está al límite."""
        self.out_window = [(ts, tk) for ts, tk in self.out_window if (ahora - ts) < 62.0]
        usados = sum(tk for _, tk in self.out_window)
        if usados + est_out <= limite_otpm or not self.out_window:
            return 0.0
        # Calculamos cuándo expira el registro más antiguo suficiente para liberar espacio
        acum = usados
        for ts, tk in self.out_window:
            acum -= tk
            if acum + est_out <= limite_otpm:
                return max(0.2, (ts + 62.0) - ahora)
        return max(0.2, (self.out_window[0][0] + 62.0) - ahora)


class AsyncQwenGroqPool:
    """
    Pool asíncrono sobre todas las keys de Qwen/Groq con:
    - Rotación entre slots disponibles según saldo real de tokens por minuto (headers HTTP).
    - Bloqueo por slot (`asyncio.Lock`) para no disparar en paralelo sobre la misma clave
      y no pasarse del límite de TPM por minuto.
    - Desactivación automática del modo `<think>` en Qwen 3/3.8 cuando el endpoint lo soporta.
    """

    def __init__(
        self,
        api_keys: Optional[List[str]] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 35.0,
        disable_thinking: bool = True,
        deadline: Optional[float] = None,
        verbose: bool = True,
    ):
        self.api_keys = api_keys if api_keys is not None else cargar_qwen_api_keys()
        if not self.api_keys:
            raise RuntimeError("No se encontraron claves QWEN_API_KEY_* o GROQ_API_KEY_* en .env")

        self.base_url, self.model = resolver_config_qwen(
            api_keys=self.api_keys,
            base_url=base_url,
            modelo=model,
            validar_en_servidor=True,
        )
        self.disable_thinking = disable_thinking
        self.deadline = deadline
        self.verbose = verbose
        self.es_groq = "groq.com" in self.base_url.lower()
        http_timeout = httpx.Timeout(connect=10.0, read=min(25.0, timeout), write=15.0, pool=10.0)
        self.slots = [
            _KeySlot(
                indice=i + 1,
                cliente=AsyncOpenAI(api_key=k, base_url=self.base_url, timeout=http_timeout, max_retries=0),
            )
            for i, k in enumerate(self.api_keys)
        ]
        self._rr_cursor = 0
        self._selector_lock = asyncio.Lock()
        self._ultima_key_usada: Optional[int] = None
        self._ultimo_log_espera_global: float = 0.0
        self._hubo_cambio_por_limite: bool = False

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    @staticmethod
    def _clasificar_limite_429(msg: str) -> str:
        low = (msg or "").lower()
        if "tokens per day" in low or "tpd" in low:
            return "TPD"
        if "requests per day" in low or "rpd" in low:
            return "RPD"
        if "output tokens" in low or "otpm" in low:
            return "OTPM"
        if "tokens per minute" in low or "tpm" in low:
            return "TPM"
        if "requests per minute" in low or "rpm" in low:
            return "RPM"
        return "RateLimit"

    def _actualizar_desde_headers(self, slot: _KeySlot, headers: Dict[str, str], costo_estimado: int) -> None:
        h_low = {k.lower(): v for k, v in headers.items()}
        rem_tok = h_low.get("x-ratelimit-remaining-tokens")
        rem_req = h_low.get("x-ratelimit-remaining-requests")
        rst_tok = _parsear_duracion_segundos(h_low.get("x-ratelimit-reset-tokens"))
        rst_req = _parsear_duracion_segundos(h_low.get("x-ratelimit-reset-requests"))

        ahora = time.monotonic()
        total_keys = len(self.slots)
        if rem_tok is not None and rem_tok.isdigit():
            slot.remaining_tokens = int(rem_tok)
            # Si queda poco margen de TPM para el próximo envío, dejamos enfriar la clave hasta el reset
            piso = max(350, min(costo_estimado, 1200))
            if slot.remaining_tokens < piso and rst_tok > 0:
                slot.cooldown_until = max(slot.cooldown_until, ahora + rst_tok + 0.15)
                self._hubo_cambio_por_limite = True
                self._log(
                    f"    [API Key #{slot.indice}] Sin margen de tokens/min (TPM restante: {slot.remaining_tokens}) "
                    f"-> enfriando {rst_tok:.1f}s, cambiando a otra API key..."
                )
        if rem_req is not None and rem_req.isdigit():
            slot.remaining_requests = int(rem_req)
            if slot.remaining_requests <= 1:
                if rst_req > 90.0:
                    slot.daily_exhausted = True
                    activos = sum(1 for s in self.slots if not s.daily_exhausted)
                    self._hubo_cambio_por_limite = True
                    self._log(
                        f"    [API Key #{slot.indice}] SIN CUOTA DIARIA (RPD agotado) -> desactivada por hoy "
                        f"({activos}/{total_keys} keys activas). Cambiando a otra API key..."
                    )
                else:
                    wait_req = max(rst_req, 5.0)
                    self._hubo_cambio_por_limite = True
                    self._log(
                        f"    [API Key #{slot.indice}] Sin margen de peticiones/min (RPM) "
                        f"-> enfriando {wait_req:.1f}s, cambiando a otra API key..."
                    )
                slot.cooldown_until = max(slot.cooldown_until, ahora + max(rst_req, 5.0))

    async def _adquirir_slot(self, est_out: int = 450) -> _KeySlot:
        while True:
            if self.deadline is not None and time.monotonic() >= self.deadline:
                raise DeadlineExceededError("Tiempo máximo alcanzado")
            async with self._selector_lock:
                ahora = time.monotonic()
                n = len(self.slots)
                elegible = None
                espera_otpm_min = 999.0
                for off in range(n):
                    idx = (self._rr_cursor + off) % n
                    s = self.slots[idx]
                    if s.daily_exhausted or s.lock.locked():
                        continue
                    if s.cooldown_until > ahora:
                        espera_otpm_min = min(espera_otpm_min, s.cooldown_until - ahora)
                        continue
                    esp_otpm = s.otpm_disponible_en(ahora, est_out) if self.es_groq else 0.0
                    if esp_otpm <= 0.0:
                        elegible = s
                        self._rr_cursor = (idx + 1) % n
                        break
                    if (ahora - s.last_otpm_log) >= 15.0:
                        s.last_otpm_log = ahora
                        self._hubo_cambio_por_limite = True
                        self._log(
                            f"    [API Key #{s.indice}] Sin tokens de salida/min disponibles (OTPM, espera {esp_otpm:.1f}s) "
                            f"-> pasando a otra API key..."
                        )
                    espera_otpm_min = min(espera_otpm_min, esp_otpm)
                if elegible is not None:
                    activos = sum(1 for s in self.slots if not s.daily_exhausted)
                    if (
                        self._ultima_key_usada is not None
                        and elegible.indice != self._ultima_key_usada
                        and self._hubo_cambio_por_limite
                    ):
                        tpm_str = str(elegible.remaining_tokens) if elegible.remaining_tokens is not None else "N/D"
                        self._log(
                            f"    [Rotación API Key] Key #{self._ultima_key_usada} -> Key #{elegible.indice} "
                            f"(activas: {activos}/{n} | TPM libre: {tpm_str})"
                        )
                        self._hubo_cambio_por_limite = False
                    self._ultima_key_usada = elegible.indice
                    await elegible.lock.acquire()
                    return elegible

                activos_lista = [s for s in self.slots if not s.daily_exhausted]
                alguna_en_vuelo = any(s.lock.locked() for s in self.slots)

                if not activos_lista:
                    if alguna_en_vuelo:
                        espera = 2.0
                    else:
                        espera = 60.0
                else:
                    esperas = [max(0.2, s.cooldown_until - ahora) for s in activos_lista if not s.lock.locked()]
                    if espera_otpm_min < 999.0:
                        esperas.append(espera_otpm_min)
                    espera = min(esperas) if esperas else 0.5

            dormir = min(espera, 60.0)
            if self.deadline is not None:
                restante = self.deadline - time.monotonic()
                if restante <= 0:
                    raise DeadlineExceededError("Tiempo máximo alcanzado")
                dormir = min(dormir, restante)

            if not alguna_en_vuelo:
                if not activos_lista:
                    if (time.monotonic() - self._ultimo_log_espera_global) >= 45.0:
                        self._ultimo_log_espera_global = time.monotonic()
                        self._log(
                            f"    [Pool Groq] Cuota agotada en todas las ({n}) API keys. "
                            f"Esperando 60s antes de reintentar (la ejecución NO se corta)..."
                        )
                elif espera >= 30.0:
                    if (time.monotonic() - self._ultimo_log_espera_global) >= 45.0:
                        self._ultimo_log_espera_global = time.monotonic()
                        self._log(
                            f"    [Pool Groq] Todas las claves en recarga/cooldown ({espera:.0f}s restantes). "
                            f"Esperando {dormir:.0f}s antes de reintentar..."
                        )
                elif (time.monotonic() - self._ultimo_log_espera_global) >= 10.0:
                    self._ultimo_log_espera_global = time.monotonic()
                    self._log(
                        f"    [Pool Groq] Todas las {len(activos_lista)} API keys activas están recargando tokens/min "
                        f"-> esperando {dormir:.1f}s..."
                    )

            await asyncio.sleep(max(0.05, dormir))

            # Si todas estaban marcadas como agotadas y no hay peticiones en vuelo, las rehabilitamos para volver a probar
            if not activos_lista and not alguna_en_vuelo:
                async with self._selector_lock:
                    ahora_post = time.monotonic()
                    for s in self.slots:
                        s.daily_exhausted = False
                        s.cooldown_until = min(s.cooldown_until, ahora_post + 0.5)

    async def chat(
        self,
        messages: List[Dict[str, str]],
        max_tokens: int = 750,
        temperature: float = 0.0,
        estimated_tokens: int = 1200,
        max_intentos: int = 1000000,
        response_format: Optional[Dict[str, Any]] = None,
        estimated_out_tokens: Optional[int] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Ejecuta una petición de chat rotando automáticamente entre todas las claves disponibles.
        Retorna `(contenido_limpio, metadata)`.
        """
        ultimo_error: Optional[Exception] = None
        est_out = (
            estimated_out_tokens
            if estimated_out_tokens is not None
            else min(max_tokens, max(120, int(estimated_tokens * 0.45)))
        )
        for _ in range(max_intentos):
            if self.deadline is not None and time.monotonic() >= self.deadline:
                raise DeadlineExceededError("Tiempo máximo alcanzado")
            slot = await self._adquirir_slot(est_out=est_out)
            try:
                kwargs: Dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                }
                if response_format is not None:
                    kwargs["response_format"] = response_format
                if self.disable_thinking and self.es_groq and "qwen" in self.model.lower():
                    kwargs["extra_body"] = {"reasoning_effort": "none"}

                raw = await asyncio.wait_for(
                    slot.cliente.chat.completions.with_raw_response.create(**kwargs),
                    timeout=35.0,
                )
                self._actualizar_desde_headers(slot, dict(raw.headers), estimated_tokens)
                resp = raw.parse()
                contenido = limpiar_tags_think(resp.choices[0].message.content or "")
                uso = getattr(resp, "usage", None)
                tot_tok = getattr(uso, "total_tokens", 0) if uso else 0
                comp_tok = getattr(uso, "completion_tokens", 0) if uso else 0
                slot.out_window.append((time.monotonic(), max(comp_tok, 120)))
                slot.requests_ok += 1
                slot.tokens_used += tot_tok
                return contenido, {"slot": slot.indice, "tokens": tot_tok}

            except asyncio.TimeoutError as e:
                ultimo_error = e
                slot.cooldown_until = max(slot.cooldown_until, time.monotonic() + 4.0)
                self._hubo_cambio_por_limite = True
                self._log(f"    [API Key #{slot.indice}] Timeout de red (>35s) -> rotando a otra API key...")

            except RateLimitError as e:
                ultimo_error = e
                slot.requests_429 += 1
                msg = str(e)
                tipo = self._clasificar_limite_429(msg)
                delay = 0.0
                headers = getattr(getattr(e, "response", None), "headers", {}) or {}
                for hk in ("retry-after", "Retry-After"):
                    if hk in headers:
                        delay = _parsear_duracion_segundos(headers[hk])
                        break
                if delay <= 0:
                    m_wait = re.search(r"try again in ([0-9hms\.]+)", msg, re.IGNORECASE)
                    if m_wait:
                        delay = _parsear_duracion_segundos(m_wait.group(1))
                if delay <= 0:
                    delay = 12.0

                self._hubo_cambio_por_limite = True
                if "tokens per day" in msg.lower() or "requests per day" in msg.lower() or delay > 120.0:
                    slot.daily_exhausted = True
                    activos = sum(1 for s in self.slots if not s.daily_exhausted)
                    self._log(
                        f"    [API Key #{slot.indice}] 429 SIN TOKENS/CUOTA ({tipo}) -> en pausa temporal "
                        f"({activos}/{len(self.slots)} keys activas). Cambiando a otra API key..."
                    )
                else:
                    self._log(
                        f"    [API Key #{slot.indice}] 429 sin tokens ({tipo}, espera {delay:.1f}s) "
                        f"-> cambiando a otra API key..."
                    )
                slot.cooldown_until = max(slot.cooldown_until, time.monotonic() + delay + 0.35)

            except APIStatusError as e:
                ultimo_error = e
                code = getattr(e, "status_code", 0)
                if code == 400 and "reasoning_effort" in str(e):
                    self.disable_thinking = False
                elif code in (401, 403):
                    slot.daily_exhausted = True
                elif code >= 500 or code == 429:
                    slot.cooldown_until = time.monotonic() + 8.0
                else:
                    slot.cooldown_until = time.monotonic() + 10.0
                    self._log(f"    [API Key #{slot.indice}] Error HTTP {code} ({e}) -> reintentando...")

            except Exception as e:
                ultimo_error = e
                slot.cooldown_until = time.monotonic() + 5.0
                self._log(f"    [API Key #{slot.indice}] Excepción de red ({e}) -> reintentando...")

            finally:
                if slot.lock.locked():
                    slot.lock.release()

        raise RuntimeError(f"Fallo tras {max_intentos} intentos en AsyncQwenGroqPool: {ultimo_error}")

    async def close(self) -> None:
        for s in self.slots:
            try:
                await asyncio.wait_for(s.cliente.close(), timeout=3.0)
            except Exception:
                pass

    def resumen(self) -> str:
        activos = sum(1 for s in self.slots if not s.daily_exhausted)
        ok = sum(s.requests_ok for s in self.slots)
        r429 = sum(s.requests_429 for s in self.slots)
        toks = sum(s.tokens_used for s in self.slots)
        return (
            f"Pool Groq/Qwen ({self.model}): {activos}/{len(self.slots)} keys activas | "
            f"OK={ok} | 429={r429} | Tokens={toks:,}"
        )
