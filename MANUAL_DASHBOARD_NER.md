# Manual de Usuario — Generador Dinámico del Dashboard de Intervenciones y NER (1929–1939)

Este documento explica paso a paso cómo generar, personalizar y utilizar el **Dashboard Analítico de Intervenciones Parlamentarias y Entidades Nombradas (NER)** del proyecto.

El módulo fue diseñado en [Creacion_graficos/generar_dashboard_ner.py](Creacion_graficos/generar_dashboard_ner.py) para ser **dinámico, reproducible y 100% autocontenido**: permite construir en pocos segundos un explorador interactivo en formato `.html` tanto para un conjunto amplio de conceptos como para **un único término específico** que se quiera investigar en profundidad.

---

## 1. ¿Cómo funciona el generador?

El script toma como entrada cualquier palabra, frase, sigla o número de ley, y realiza automáticamente el siguiente recorrido sobre el corpus parlamentario depurado (**64.546 intervenciones**, 1929–1939, tras auditar todas las intervenciones de más de 500 palabras, eliminar duplicados y documentos impresos pegados, y separar las intervenciones mezcladas entre distintos oradores o Presidencia de Cámara):

1. **Normalización flexible de la consulta**: Ignora diferencias entre mayúsculas y minúsculas, tildes, signos de puntuación, puntos de miles en leyes (`Ley 11.693` equivale a `ley 11693`), puntos en siglas (`U.I.A.` equivale a `uia`) y contempla plurales regulares.
2. **Cruce documental completo**: Por cada discurso donde aparece el término buscado, recupera el **Año**, la **Fecha exacta**, la **Sesión / Reunión**, el **Archivo PDF de origen**, el **Número de página**, la **Cámara**, el **Parlamentario**, el **Partido político**, la **Provincia**, la **Ley que se está tratando** y las **Entidades NER** co-ocurrentes.
3. **Exportación HTML autocontenida y CSV del corpus completo**: Genera un único archivo `.html` con todos los datos, estilos y lógica embebidos (**sin requerir conexión a internet**) y exporta automáticamente en la raíz del repositorio el archivo CSV sobre toda la base de datos depurada (`intervenciones_1929_1939.csv`, con las variables de orador, partido, coalición, provincia, observaciones del padrón, cámara, rol, año, fecha, sesión, tipo de sesión, código de tomo, archivo, número de página y texto de la intervención).

---

## 2. Cómo generar un Dashboard desde la Terminal

Ubicado en la carpeta raíz del repositorio y con el entorno virtual activado, podés ejecutar el generador de tres maneras según tu objetivo:

### Caso A: Centrarse en UN único término específico
Si el día de mañana querés analizar exclusivamente un concepto puntual (por ejemplo, `"Banco Central"`, `"Yerba mate"`, `"Chilled beef"`, `"Junta Reguladora de Vinos"` o `"Ley 11.693"`), pasá ese término con el parámetro `--palabras`:

```bash
python Creacion_graficos/generar_dashboard_ner.py \
  --palabras "Banco Central" \
  --titulo "Debate Parlamentario sobre el Banco Central (1929–1939)" \
  --salida Creacion_graficos/graficos/dashboard_banco_central.html
```

Otro ejemplo enfocado únicamente en un producto o región:

```bash
python Creacion_graficos/generar_dashboard_ner.py \
  --palabras "Yerba mate" \
  --titulo "Debate sobre la Regulación de la Yerba Mate (1929–1939)" \
  --salida Creacion_graficos/graficos/dashboard_yerba_mate.html
```

### Caso B: Analizar varios términos combinados a la vez
Podés pasar todas las palabras o frases que quieras separadas por espacios (usando comillas cuando sean frases de más de una palabra):

```bash
python Creacion_graficos/generar_dashboard_ner.py \
  --palabras "Junta Reguladora de Vinos" "Ley 12.137" "Ley 12.355" "Vitivinícola" \
  --titulo "Política Vitivinícola en el Congreso Nacional (1929–1939)" \
  --salida Creacion_graficos/graficos/dashboard_vinos.html
```

### Caso C: Regenerar el Dashboard General de Política Comercial (por defecto)
Si lo ejecutás sin parámetros, lee automáticamente **únicamente** los términos del archivo [`Lista temas para delimitar intervenciones de política comercial en general.pdf`](Lista%20temas%20para%20delimitar%20intervenciones%20de%20pol%C3%ADtica%20comercial%20en%20general.pdf) junto con sus variaciones morfológicas directas (singular/plural y masculino/femenino como `política comercial` / `políticas comerciales`, `comercial` / `comerciales`, `arancel` / `aranceles`, `lazo/s ...` y `para-arancelaria/o`, excluyendo `internacional` suelta y totalizando **63 términos y expresiones normalizadas**). Guarda el resultado en [Creacion_graficos/graficos/dashboard_politica_comercial_1929_1939.html](Creacion_graficos/graficos/dashboard_politica_comercial_1929_1939.html):

```bash
python Creacion_graficos/generar_dashboard_ner.py
```

También podés pasarle cualquier otro archivo `.pdf` o `.txt` con tus propios términos usando `--archivo-palabras`:

```bash
python Creacion_graficos/generar_dashboard_ner.py \
  --archivo-palabras "Lista Entidades - OCT26.pdf" \
  --titulo "Entidades Económicas e Institucionales (1929–1939)" \
  --salida Creacion_graficos/graficos/dashboard_entidades.html
```

### Parámetros disponibles en línea de comandos

| Parámetro | Descripción | Valor por defecto |
| :--- | :--- | :--- |
| `--palabras` | Uno o más términos, frases, siglas o leyes a buscar en los discursos. | Toma los términos del archivo indicado en `--archivo-palabras`. |
| `--archivo-palabras` | Ruta a un PDF o archivo `.txt` con la lista de palabras/temas a delimitar. | `Lista temas para delimitar intervenciones de política comercial en general.pdf` y sus variaciones morfológicas directas (63 términos normalizados, excluyendo `internacional` suelta). |
| `--titulo` | Título principal que se mostrará en el encabezado del dashboard HTML. | `"Política Comercial Argentina entre Crisis (1929–1939) — Explorador de Intervenciones y Gráficos"` |
| `--salida` | Ruta donde se guardará el archivo `.html` generado. | `Creacion_graficos/graficos/dashboard_politica_comercial_1929_1939.html` |
| `--csv` | Ruta opcional donde exportar la tabla `.csv` sobre toda la base de datos. | `intervenciones_1929_1939.csv` en la raíz del repositorio (`64.546` intervenciones · 16 columnas). |
| `--recalcular` | Fuerza la descarga fresca de las 13 tablas desde Supabase en lugar de leer el caché local (`cache_intervenciones_enriquecidas.pkl.gz`). | Desactivado (usa el caché local instantáneo). |

---

## 3. Cómo llamarlo desde un Script de Python o Jupyter Notebook

También podés importar la función `generar_dashboard_desde_palabras` directamente desde cualquier script de Python o notebook de análisis:

```python
from Creacion_graficos.generar_dashboard_ner import generar_dashboard_desde_palabras

# Ejemplo: generar un dashboard centrado exclusivamente en un término específico
ruta_html = generar_dashboard_desde_palabras(
    lista_palabras=["Control de cambios"],
    titulo_dashboard="El Régimen de Control de Cambios en el Congreso (1929–1939)",
    ruta_salida="Creacion_graficos/graficos/dashboard_control_cambios.html",
)

print(f"Dashboard listo en: {ruta_html}")
```

---

## 4. Guía de Uso de los Filtros y Apartados del Dashboard

Una vez abierto el archivo `.html` en cualquier navegador web, contás con las siguientes herramientas interactivas:

### A. Selección Múltiple en Todos los Desplegables
Cada uno de los filtros superiores (**Año**, **Provincia**, **Partido Político**, **Ley Tratada**, **Sesión**, **Archivo PDF**, **Cámara**, **Concepto Buscado** y **Entidad NER**) funciona como un desplegable de **selección múltiple**:
* Al abrir un desplegable, podés tildar **una o varias casillas al mismo tiempo** (por ejemplo, seleccionar simultáneamente `Buenos Aires`, `Santa Fe` y `Córdoba`, o seleccionar a la vez `Ley N° 11.693` y `Ley N° 11.747`).
* Dentro de cada desplegable disponés de un **buscador interno** para encontrar rápidamente una ley, sesión, partido o archivo PDF, junto con los botones **«Seleccionar visibles»** y **«Limpiar»**.
* En la parte superior también contás con una **barra rápida de años (1929–1939)** donde podés activar o desactivar varios años con un solo clic.

### B. Filtro Desplegable de Fecha por Rango (`Inicio – Fin`)
El filtro **«6. Fecha de la Sesión (Inicio – Fin)»** despliega un panel con dos selectores de calendario:
* **Fecha Inicio (Desde)** y **Fecha Fin (Hasta)**: permiten acotar las intervenciones a cualquier intervalo cronológico exacto entre el `01/01/1929` y el `31/12/1939`.
* **Períodos y Debates Clave**: incluye atajos de un clic para situarse en debates históricos específicos (como el tratamiento del Pacto Roca-Runciman en julio–agosto de 1933, la sanción de la Ley de Carnes en agosto–septiembre de 1933, la creación del Banco Central en enero–marzo de 1935 o la investigación del comercio de carnes en el Senado en junio–septiembre de 1935).

### C. Los 6 Apartados Sincronizados
Cualquier cambio en los filtros actualiza de manera instantánea las tarjetas de resumen y los seis apartados del dashboard:
1. **1. Gráficos Interactivos a Pedido** *(pestaña inicial)*: Incluye un **Constructor de Gráficos a Pedido** (con 9 atajos rápidos y selectores combinables de métrica —N° de intervenciones, N° de palabras, promedio, menciones y tasas per cápita por cantidad de diputados de la provincia—, eje principal, serie de color y 6 tipos de visualización incluyendo barras agrupadas/apiladas/100%, líneas, barras horizontales y mapa de calor; exportación directa en **PNG** y **CSV**) y un **Panel Simultáneo de los 4 Ejes Fundamentales** (Intervenciones por Año, Palabras por Año, Participación Provincial **per-capitalizada por diputados** y Participación por Partido Político). **Cada gráfico posee sus propios menús desplegables independientes** (**Partidos**, **Provincias**, **Años**, **Cámaras**, etc.) que comienzan con todos los elementos seleccionados y permiten ir desmarcando valores o agrupar los desmarcados en **«Otros»** sin alterar los demás gráficos.
2. **2. Intervenciones Parlamentarias**: Tabla documental con Fecha, Año, Sesión, Archivo PDF, N° de Página, Provincia, Parlamentario, Partido, Ley Tratada y extracto del discurso con los términos resaltados. El botón **«Ver ficha»** abre una ventana emergente con el **texto completo íntegro de la intervención** (con salto automático a la primera coincidencia resaltada), coalición política y observaciones históricas del padrón.
3. **3. Leyes Tratadas en Recinto**: Ranking y buscador de las leyes nacionales que se están tratando cuando ocurren las intervenciones, con conteo de discursos, palabras, sesiones, cámaras y años.
4. **4. Sesiones, Fechas y Archivos (1929–1939)**: Gráfico de evolución anual desglosado por cámara y listado detallado de cada sesión parlamentaria y su tomo PDF.
5. **5. Provincias, Partidos y Oradores**: Tablas comparativas de participación provincial (en valores absolutos y ponderada per cápita según las 158 bancas de Diputados y 30 del Senado), bloques políticos y legisladores más activos.
6. **6. Palabras Buscadas y Entidades NER**: Frecuencia de cada término buscado y desglose de instituciones económicas, países y tratados detectados por el motor NER.

### D. Exportación a Excel / CSV
El botón superior **«Exportar selección (CSV)»** descarga en el acto un archivo `.csv` (codificado en UTF-8 con BOM para abrirse directamente en Microsoft Excel) que contiene únicamente las intervenciones que cumplen con los filtros activos en ese momento.
