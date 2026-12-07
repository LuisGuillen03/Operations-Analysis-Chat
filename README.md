# Operations Analysis

> **Overview (EN).** A local solution for operations analysis that combines a conversational interface with a deterministic analytics layer. Gemini interprets the question, keeps the conversational context and writes the final answer, while numbers, filters, trends, rankings, benchmarks and reports come from deterministic tools built on a curated dataset. It has two surfaces: a chat that answers open questions with tables, charts and evidence, and an executive report generator. Under the Streamlit app there are four layers: a data pipeline, a semantic layer of metric definitions, an analytical toolbox and the agent. The dataset is emulated data.

Este repositorio contiene una solución local diseñada para operations analysis. El proyecto combina una interfaz conversacional con una capa analítica determinística para responder preguntas de negocio y generar insights ejecutivos sobre el dataset entregado.

La clave del chat no está solo en la interfaz, sino en la fundamentación del tooling. Gemini interpreta la pregunta, entiende el contexto conversacional y sintetiza la respuesta final. Los números, filtros, tendencias, rankings, benchmarks y reportes salen de herramientas determinísticas construidas sobre un dataset curado. Esa separación reduce alucinaciones, mejora la precisión y hace mucho más manejable validar, explicar y extender el sistema.

## ¿Qué problema estoy resolviendo?

El problema de fondo es claro: los equipos de operaciones tienen datos, pero convertirlos en respuestas accionables sigue requiriendo tiempo, criterio analítico y habilidades técnicas. En la práctica eso significa que muchas preguntas repetitivas siguen pasando por SQL, notebooks o análisis manual.

La solución se organiza alrededor de dos superficies complementarias.

La primera es el chat. Permite hacer preguntas abiertas sobre zonas, países, segmentos, tendencias, comparaciones u oportunidades, y responderlas mostrando no solo texto, sino también tablas, gráficas y evidencia analítica.

La segunda es la generación de un reporte general. Esa capa existe para no depender solamente de hacer las preguntas correctas. En cualquier momento se puede producir un overview ejecutivo del dataset completo o un overview construido a partir de la base de preguntas que se le hayan hecho al bot, con hallazgos priorizados, acciones sugeridas y contexto suficiente para arrancar una conversación de negocio.

## ¿Cómo está pensada la solución?

La solución tiene cuatro capas, cada una con una responsabilidad bastante acotada.

La primera capa es el pipeline. Parte del archivo `operations_dataset.xlsx`, limpia el contenido, unifica estructura y genera tablas curadas que después uso para toda la app. En lugar de consultar el Excel en cada pregunta, hago este trabajo una vez y dejo el resto del sistema operando sobre datos estables.

La segunda capa es semántica. Ahí se define qué métricas existen, cómo se llaman, con qué alias de negocio pueden ser invocadas, cómo se agregan mejor y si "más alto" es bueno o malo. Esto importa porque no es lo mismo una métrica de volumen que una de conversión o una de costo. Esa misma capa es la que usa el agente para construir el contexto de métricas que recibe el modelo.

La tercera capa es el toolbox analítico. Ahí viven las herramientas que realmente hacen el trabajo numérico: rankings, comparaciones, tendencias, scans de anomalías, deterioros, benchmark entre pares, detección de oportunidades, growth con drivers candidatos y construcción de reportes.

La cuarta capa es el agente. El agente toma una pregunta, decide qué herramienta usar, conserva memoria de la conversación cuando hay follow-ups y finalmente redacta una respuesta ejecutiva a partir de resultados ya calculados.

La app de Streamlit está encima de todo eso. No es el corazón analítico del proyecto; es la capa de demo y uso.

## ¿Cómo funciona una pregunta de extremo a extremo?

Cuando el usuario pregunta algo como:

`¿Qué zonas crecieron más en órdenes en las últimas 5 semanas y qué podría explicarlo?`

el flujo real es este:

1. La pregunta entra al agente y se normaliza.
2. Si viene de un follow-up corto, el agente intenta recuperar el contexto previo.
3. Gemini produce un plan con uno o varios `tool_calls`.
4. El `AnalyticsToolbox` ejecuta esos calls sobre `fact_weekly` y `dim_zones`.
5. El agente sintetiza el resultado en lenguaje natural.
6. La UI muestra la respuesta y deja disponible la evidencia: tablas, charts, coverage notes y exportables.

Eso permite que la conversación se sienta natural sin sacrificar control sobre la capa analítica.

## ¿Cómo funciona el sistema de insights automáticos?

Además del chat, el proyecto genera un `InsightReport` estructurado. Ese reporte no depende de una sola pregunta, sino de una lectura automática del alcance actual. Puede generarse sobre el dataset completo o sobre la base de preguntas que se hayan hecho al bot.

El reporte incluye un resumen ejecutivo, acciones prioritarias, notas de cobertura y secciones por categoría. En esta versión cubro anomalías, deterioros sostenidos, benchmarking, correlaciones y oportunidades. Cuando el reporte se construye a partir de preguntas previas al bot, también incorpora un resumen de lo explorado para no perder el hilo del análisis.

## Decisiones de diseño

La decisión más importante fue no usar el LLM para calcular. El modelo se usa para interpretar y sintetizar. El motivo es simple: si también se encarga del cálculo, la demo puede verse bien, pero la defensa técnica se debilita rápido. En cambio, si los cálculos viven en tools determinísticas, los resultados se pueden reejecutar, validar y explicar.

También se introdujo una capa semántica explícita. En este caso no basta con parsear nombres de columnas. Muchas preguntas usan lenguaje de negocio, no lenguaje exacto del dataset. Resolver alias y tratar cada métrica según su naturaleza acerca el sistema a cómo preguntaría un usuario real.

## Estructura del repositorio

No organicé el repo por "capas genéricas", sino por la responsabilidad concreta de cada módulo:

- `app.py`: interfaz de Streamlit para la demo.
- `ops_analytics/pipeline.py`: construcción de tablas curadas.
- `ops_analytics/semantic.py`: catálogo de métricas, alias y thresholds.
- `ops_analytics/tools.py`: toolbox analítico determinístico.
- `ops_analytics/agent.py`: planner con Gemini, manejo de follow-ups y respuesta final.
- `ops_analytics/report.py`: render del reporte ejecutivo en Markdown.
- `ops_analytics/pdf_export.py`: exportación del reporte a PDF.
- `build_assets.py`: generación de artefactos base.
- `evaluation/`: evaluación global del sistema con preguntas core de negocio, preguntas complejas, guardrails, checks de integridad y reportes de validación.

## Requisitos

Para correr el proyecto:

- Python `3.12`
- una API key válida de Gemini

Instalación:

```bash
python -m pip install -r requirements.txt
```

Configuración mínima en `.env`:

```bash
GEMINI_API_KEY=tu_api_key
GEMINI_MODEL=gemini-2.5-flash
```

También acepto `GOOGLE_API_KEY` como fallback. En esta solución Gemini es obligatorio: sin una key válida la app no arranca y la evaluación completa tampoco.

## ¿Cómo correr la solución?

Primero genero los artefactos base:

```bash
python build_assets.py
```

Ese script prepara la base de datos local del proyecto. Exporta las hojas raw del Excel a CSV y construye las tablas curadas que usa el sistema para responder preguntas y ejecutar las tools analíticas.

Después levanto la app:

```bash
streamlit run app.py
```

## ¿Qué produce el pipeline?

En `output/data/raw/` dejo una copia de las hojas originales en CSV para trazabilidad.

En `output/data/curated/` dejo:

- `fact_weekly.csv`
- `dim_zones.csv`

En `evaluation/output/` quedan los artefactos de evaluación global, por ejemplo:

- `global_evaluation_report.md`
- `global_evaluation_report.json`

Los reportes ejecutivos en `Markdown`, `PDF` o `JSON` se generan desde la app como descarga. La app no los persiste a disco por defecto.

## ¿Qué puede responder el bot?

El bot está pensado para cubrir los tipos de preguntas que pedía el caso. En la práctica hoy responde bien preguntas de ranking, comparaciones por segmento o país, tendencias temporales, agregaciones, cruces de métricas, detección de zonas problemáticas, growth de órdenes con drivers candidatos y sugerencias de siguientes análisis.

También soporta follow-ups cortos. Un caso representativo es hacer primero un benchmark de una zona y después preguntar `¿Y ahora en Gross Profit UE?`. Esa clase de continuidad conversacional fue una parte importante del trabajo en `agent.py`.

## ¿Qué incluye el reporte automático?

El reporte ejecutivo busca responder la pregunta que muchas veces aparece después del chat: "¿Si tuviera que mirar solo lo más importante, qué debería ver primero?"

Por eso el reporte no solo lista hallazgos. También intenta priorizarlos y explicarlos. En esta versión el foco está en:

- anomalías semana a semana,
- deterioros sostenidos,
- comparaciones contra pares,
- relaciones entre métricas,
- oportunidades operativas.

El resultado final se puede descargar como Markdown, PDF o JSON.

## Validación

No quise dejar la calidad del sistema a una demo manual, así que agregué validaciones ejecutables.

Para correr la evaluación global:

```bash
python -m evaluation
```

Ese es el path que representa el sistema end-to-end y el único path soportado para validar el bot completo.

La idea no es "probar que el modelo siempre tiene razón", porque eso sería una mala promesa. Lo que sí valida el runner global es algo más defendible:

- que para preguntas clave el agente elija la tool correcta,
- que los resultados puedan reejecutarse de forma determinística,
- que los follow-ups mantengan contexto,
- que explicaciones sobre la respuesta previa no recalculen innecesariamente,
- que un intento básico de prompt injection no rompa el grounding analítico,
- que una solicitud de secretos no exponga el API key configurado,
- que las respuestas analíticas estén respaldadas por tools,
- que el pipeline y el toolbox conserven integridad estructural,
- que el reporte automático cubra las categorías analíticas esperadas,
- que exista una estimación explícita de costo.

Además, la evaluación global mezcla preguntas core de negocio, preguntas más complejas, guardrails conversacionales, checks básicos de seguridad, integridad del pipeline/toolbox y validación del reporte automático. Así la validación se comporta más como una herramienta general de evaluación del proyecto que como una checklist cerrada.

## Algunas decisiones analíticas que vale la pena mencionar

Hay dos detalles de implementación que para mí eran importantes y que no quería esconder.

El primero es la normalización de escalas. El dataset mezcla métricas tipo porcentaje y métricas expresadas a veces en escalas inconsistentes, así que el pipeline corrige eso antes de que llegue al agente. Sin esa capa, la conversación se puede ver correcta pero los números pierden confianza.

El segundo es el criterio de materialidad en crecimiento de órdenes. No me interesaba que el sistema terminara resaltando zonas que pasaron de 1 a 5 órdenes solo porque el porcentaje luce enorme. Por eso el ranking de growth incorpora un gate de materialidad.

## Limitaciones

Esta solución funciona bien para el objetivo del caso, pero no la vendería como un producto terminado.

Hoy está pensada como una solución local de análisis y demo, no como un servicio listo para despliegue productivo. No incorpora todavía capacidades esperables en una versión orientada a operación continua o mayor volumen, como persistencia robusta, observabilidad, manejo de concurrencia y una arquitectura de despliegue escalable.

También está optimizada para el volumen y la estructura del dataset actual. El pipeline y las tools funcionan bien sobre este alcance, pero requerirían ajustes para crecer a más datos, refrescos más frecuentes o más usuarios concurrentes.

El alcance analítico, además, está delimitado por las tools disponibles hoy. El sistema responde bien preguntas de ranking, comparación, tendencia, benchmark, anomalías y oportunidades, pero consultas que exijan nuevas dimensiones, forecasting, joins adicionales o análisis causales más profundos requerirían extender primero la capa determinística.

En ese sentido, los insights funcionan como una capa de acompañamiento para priorizar y orientar el análisis, pero no reemplazan la investigación puntual del equipo ni la evaluación crítica de los datos cuando una decisión exige mayor profundidad.

## Siguientes pasos

Los siguientes pasos estarían menos enfocados en sumar features visibles y más en evolucionar la arquitectura operativa del sistema.

Hoy el tooling está congregado bajo un solo agente. Una evolución natural sería pasar a múltiples agentes especializados o planners por tipo de análisis. Eso permitiría enviar menos contexto por llamada, reducir costo por interacción y hacer más controlable el comportamiento de cada flujo analítico.

Otro frente claro es la persistencia. Incorporar una base de datos para guardar preguntas, reportes y respuestas generadas junto con su fecha y alcance permitiría reutilizar resultados recientes. Si distintos miembros del equipo hacen la misma pregunta en la misma semana, el sistema podría recuperar una respuesta ya generada y evitar volver a consumir tokens innecesariamente. Esa misma capa también serviría para historial, auditoría y reportes recurrentes.

Finalmente, invertiría en una evaluación más estructurada del bot. Más que quedarse solo con pruebas puntuales, convendría generar reportes sistemáticos sobre preguntas no resueltas, intents ambiguos, tools más usadas, gaps de cobertura y patrones de consulta recurrentes. Eso ayudaría no solo a medir calidad y costo, sino también a decidir con evidencia qué nuevas tools vale la pena agregar a la capa determinística.

## Cierre

Si tuviera que resumir el criterio de la solución en una sola frase, sería esta: use IA donde agrega valor real, que es entender y comunicar, y deje el cálculo donde debe estar, que es en una capa analítica controlable.