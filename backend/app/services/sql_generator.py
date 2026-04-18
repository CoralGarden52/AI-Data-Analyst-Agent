from __future__ import annotations

from app.models import IntentSpec, JoinPlan, LogicalPlan


class SQLGenerator:
    def compile(self, intent: IntentSpec, join_plan: JoinPlan, plan: LogicalPlan) -> str:
        metric = plan.metrics[0]
        metric_name = metric["name"]
        metric_expr = metric["expr"]

        current_start = intent.time_range["start"]
        current_end = intent.time_range["end"]
        previous_start = intent.time_range["previous_start"]
        previous_end = intent.time_range["previous_end"]

        group_exprs = [d for d in plan.group_by if d]
        dim_aliases = [f"{expr} as {self._dim_alias(expr)}" for expr in group_exprs]
        select_dims = ",\n    ".join(dim_aliases) if dim_aliases else "'all' as segment"
        group_by_sql = ", ".join(group_exprs) if group_exprs else ""

        where_filters = [
            f"f.{plan.time_field} between '{previous_start}' and '{current_end}'",
            *plan.filters,
        ]
        where_sql = " and ".join(where_filters)

        join_sql = self._render_joins(join_plan)

        current_expr = (
            f"sum(case when f.{plan.time_field} between '{current_start}' and '{current_end}' "
            f"then ({self._inner_expr(metric_expr)}) else 0 end)"
        )
        previous_expr = (
            f"sum(case when f.{plan.time_field} between '{previous_start}' and '{previous_end}' "
            f"then ({self._inner_expr(metric_expr)}) else 0 end)"
        )

        sql = f"""
select
    {select_dims},
    {current_expr} as current_{metric_name},
    {previous_expr} as previous_{metric_name},
    ({current_expr} - {previous_expr}) as metric_delta
from {join_plan.base_table} f
{join_sql}
where {where_sql}
"""
        if group_by_sql:
            sql += f"\ngroup by {group_by_sql}\n"
        sql += f"order by {plan.order_by}\nlimit {plan.limit}"
        return sql.strip()

    @staticmethod
    def _render_joins(join_plan: JoinPlan) -> str:
        chunks = []
        used_alias: set[str] = set()
        for idx, join in enumerate(join_plan.joins, start=1):
            alias = "".join(part[0] for part in join.table.split("_") if part)[:3].lower() or f"t{idx}"
            if alias in used_alias:
                alias = f"{alias}{idx}"
            used_alias.add(alias)
            chunks.append(f"{join.join_type} join {join.table} {alias} on {join.on}")
        return "\n".join(chunks)

    @staticmethod
    def _dim_alias(expr: str) -> str:
        return expr.split(".")[-1]

    @staticmethod
    def _inner_expr(metric_expr: str) -> str:
        text = metric_expr.strip()
        lower = text.lower()
        if lower.startswith("sum(") and text.endswith(")"):
            return text[4:-1]
        return text
