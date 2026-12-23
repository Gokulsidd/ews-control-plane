"""Safe, deterministic JSON policy evaluator for Enterprise parallel approval gates."""

from __future__ import annotations

from typing import Any


def evaluate_policy_condition(condition: dict[str, Any], ctx: dict[str, Any]) -> bool:
    """Evaluate a declarative approval policy tree without dynamic code execution.

    Supported keys:
      - {"always": true}
      - {"all": [cond1, cond2, ...]}
      - {"any": [cond1, cond2, ...]}
      - {"discount_bps_gt": 1500}
      - {"total_minor_gte": 2500000}
      - {"seats_gte": 50}
      - {"payment_terms_in": ["net_30", "net_60", "waived"]}
      - {"deployment_model_in": ["dedicated_cloud", "on_premises"]}
      - {"plan_code_in": ["gold", "enterprise_custom"]}
    """
    if not condition:
        return False

    if condition.get("always") is True:
        return True

    if "all" in condition:
        return all(evaluate_policy_condition(sub, ctx) for sub in condition["all"])

    if "any" in condition:
        return any(evaluate_policy_condition(sub, ctx) for sub in condition["any"])

    if "discount_bps_gt" in condition:
        return int(ctx.get("discount_bps", 0)) > int(condition["discount_bps_gt"])

    if "total_minor_gte" in condition:
        return int(ctx.get("total_minor", 0)) >= int(condition["total_minor_gte"])

    if "seats_gte" in condition:
        return int(ctx.get("seats", 0)) >= int(condition["seats_gte"])

    if "payment_terms_in" in condition:
        allowed = {str(v).lower() for v in condition["payment_terms_in"]}
        return str(ctx.get("payment_terms", "")).lower() in allowed

    if "deployment_model_in" in condition:
        allowed = {str(v).lower() for v in condition["deployment_model_in"]}
        return str(ctx.get("deployment_model", "")).lower() in allowed

    if "plan_code_in" in condition:
        allowed = {str(v).lower() for v in condition["plan_code_in"]}
        return str(ctx.get("plan_code", "")).lower() in allowed

    return False
