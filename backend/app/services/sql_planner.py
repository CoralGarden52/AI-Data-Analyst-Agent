from __future__ import annotations

from app.models import IntentSpec, JoinPlan, LogicalPlan
from app.services.metadata_store import MetadataStore


class SQLPlanner:
    def __init__(self, metadata: MetadataStore):
        self.metadata = metadata

    def build_plan(self, intent: IntentSpec, join_plan: JoinPlan, limit: int = 20) -> LogicalPlan:
        metrics = self.metadata.get_metrics()

        metric_specs: list[dict[str, str]] = []
        for metric_name in intent.metrics:
            info = metrics.get(metric_name)
            if not info:
                continue
            metric_specs.append({"name": metric_name, "expr": info["expr"]})

        if not metric_specs:
            for metric_name, metric_info in metrics.items():
                metric_specs.append({"name": metric_name, "expr": metric_info.get("expr", metric_name)})
                break
        if not metric_specs:
            metric_specs.append({"name": "metric", "expr": "count(*)"})

        where_filters = []
        for f in intent.filters:
            where_filters.append(f"f.{f['field']} {f['op']} '{f['value']}'")

        compare_mode = "previous_period" if intent.time_range.get("compare") == "previous_period" else "none"

        time_field = "time_field"
        for spec in metric_specs:
            info = metrics.get(spec["name"], {})
            default_time = str(info.get("default_time_field") or "")
            if default_time:
                time_field = default_time
                break

        return LogicalPlan(
            base_table=join_plan.base_table,
            metrics=metric_specs,
            group_by=intent.dimensions,
            filters=where_filters,
            time_field=time_field,
            compare_mode=compare_mode,
            order_by="metric_delta asc",
            limit=limit,
        )
