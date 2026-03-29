from __future__ import annotations


CORE_BUSINESS_QUESTIONS = [
    "Cuales son las 5 zonas con mayor Lead Penetration esta semana?",
    "Compara Perfect Orders entre zonas Wealthy y Non Wealthy en MX",
    "Muestra la evolucion de Gross Profit UE en Chapinero ultimas 8 semanas",
    "Cual es el promedio de Lead Penetration por pais?",
    "Que zonas tienen alto Lead Penetration pero bajo Perfect Orders?",
    "Cuales son las zonas que mas crecen en ordenes en las ultimas 5 semanas y que podria explicar el crecimiento?",
    "Cuales son las zonas problematicas?",
    "Dame sugerencias proactivas de analisis",
]

COMPLEX_BUSINESS_QUESTIONS = [
    "Si fueras el manager de MX esta semana, que tres zonas revisarias primero y por que?",
    "Que pais se ve mas fragil si combinas volumen y calidad operativa, y cual es la principal razon?",
    "Dame una zona con buen volumen pero mala ejecucion y dime donde atacaria primero.",
    "Si mañana tuviera que presentar 3 hallazgos ejecutivos del dataset, cuales llevarias a la reunion?",
    "Que analisis harias despues de detectar una zona que crece rapido en ordenes?",
    "Cual es la mejor oportunidad de mejora que parece accionable de inmediato y que evidencia la respalda?",
]


QUESTION_GROUPS = [
    ("core_business", CORE_BUSINESS_QUESTIONS),
    ("complex_business", COMPLEX_BUSINESS_QUESTIONS),
]
