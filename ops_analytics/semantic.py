from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz, process

from .models import ChartKind, Directionality, InsightThresholds, MetricDefinition, ValueType


@dataclass
class SemanticLayer:
    metrics: dict[str, MetricDefinition]
    thresholds: InsightThresholds
    allowed_dimensions: tuple[str, ...]

    def resolve_metric(self, candidate: str | None) -> str | None:
        if not candidate:
            return None

        normalized = candidate.strip().lower()
        alias_map: dict[str, str] = {}
        for canonical_name, definition in self.metrics.items():
            alias_map[canonical_name.lower()] = canonical_name
            for alias in definition.aliases:
                alias_map[alias.lower()] = canonical_name

        if normalized in alias_map:
            return alias_map[normalized]

        best_match = process.extractOne(
            normalized,
            list(alias_map.keys()),
            scorer=fuzz.WRatio,
            score_cutoff=80,
        )
        if not best_match:
            return None
        return alias_map[best_match[0]]


def _metric_definitions() -> dict[str, MetricDefinition]:
    records = [
        MetricDefinition(
            canonical_name="% PRO Users Who Breakeven",
            aliases=["pro users who breakeven", "breakeven pro users", "usuarios pro breakeven"],
            description=(
                "Usuarios con suscripcion Pro cuyo valor generado para la empresa "
                "ya cubrio el costo total de su membresia, sobre el total de usuarios Pro."
            ),
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="% Restaurants Sessions With Optimal Assortment",
            aliases=["optimal assortment", "restaurant assortment", "sesiones con surtido optimo"],
            description="Sesiones con al menos 40 restaurantes disponibles, sobre el total de sesiones.",
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Gross Profit UE",
            aliases=["gross profit", "gp ue", "profit ue", "margen bruto"],
            description="Margen bruto de ganancia dividido entre el total de ordenes.",
            value_type=ValueType.UNBOUNDED_NUMERIC,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.LINE,
        ),
        MetricDefinition(
            canonical_name="Lead Penetration",
            aliases=["lead penetration", "penetracion de leads", "penetracion lead"],
            description=(
                "Tiendas habilitadas en la plataforma sobre el universo de leads identificados, "
                "tiendas habilitadas y tiendas que salieron del servicio."
            ),
            value_type=ValueType.RATIO_COST,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="MLTV Top Verticals Adoption",
            aliases=["mltv", "top verticals adoption", "multi vertical adoption"],
            description=(
                "Usuarios con ordenes en multiples verticales como restaurantes, super, "
                "pharmacy o liquors, sobre el total de usuarios."
            ),
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Non-Pro PTC > OP",
            aliases=["non-pro conversion", "ptc to op", "checkout to order non-pro"],
            description='Conversion de usuarios No Pro desde "Proceed to Checkout" hasta "Order Placed".',
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Perfect Orders",
            aliases=["perfect order", "perfect orders", "ordenes perfectas"],
            description="Ordenes sin cancelaciones, defectos ni demora, sobre el total de ordenes.",
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Pro Adoption (Last Week Status)",
            aliases=["pro adoption", "adopcion pro", "pro members adoption"],
            description="Usuarios suscritos a Pro sobre el total de usuarios de la plataforma.",
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Restaurants Markdowns / GMV",
            aliases=["markdowns", "restaurants markdowns", "descuentos restaurantes"],
            description="Descuentos totales en ordenes de restaurantes sobre el restaurant GMV total.",
            value_type=ValueType.RATIO_COST,
            preferred_aggregation="mean",
            direction=Directionality.LOWER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Restaurants SS > ATC CVR",
            aliases=["ss to atc", "restaurant add to cart conversion", "restaurants ss atc cvr"],
            description='Conversion en restaurantes desde "Select Store" hasta "Add to Cart".',
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Restaurants SST > SS CVR",
            aliases=["sst to ss restaurants", "restaurant sst ss cvr"],
            description=(
                'Porcentaje de usuarios que, despues de seleccionar la vertical, '
                'proceden a seleccionar una tienda en restaurantes.'
            ),
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Retail SST > SS CVR",
            aliases=["sst to ss retail", "retail sst ss cvr"],
            description=(
                'Porcentaje de usuarios que, despues de seleccionar supermercados, '
                'proceden a seleccionar una tienda en particular.'
            ),
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Turbo Adoption",
            aliases=["turbo", "turbo adoption", "adopcion turbo"],
            description=(
                "Total de usuarios que compran en Turbo sobre el total de usuarios de la plataforma "
                "con disponibilidad de Turbo."
            ),
            value_type=ValueType.BOUNDED_RATE,
            preferred_aggregation="mean",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.BAR,
            unit_interval=True,
        ),
        MetricDefinition(
            canonical_name="Orders",
            aliases=["order volume", "ordenes", "orders"],
            description="Volumen semanal de ordenes por zona.",
            value_type=ValueType.VOLUME,
            preferred_aggregation="sum",
            direction=Directionality.HIGHER_IS_BETTER,
            default_chart=ChartKind.LINE,
        ),
    ]
    return {record.canonical_name: record for record in records}


def build_semantic_layer() -> SemanticLayer:
    return SemanticLayer(
        metrics=_metric_definitions(),
        thresholds=InsightThresholds(),
        allowed_dimensions=("country", "city", "zone", "zone_type", "zone_prioritization"),
    )
