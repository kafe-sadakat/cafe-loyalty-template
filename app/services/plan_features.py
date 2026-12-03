"""Plan özellikleri (PLAN_FEATURES): abonelik planında olmayan özelliğin uçlarını kapatır.

Rota: `dependencies=[Depends(require_feature("push"))]` → plan dışıysa 403 {"error": "plan_feature"} (main.py işleyicisi).
Panel: `panel_context()` şablona `plan_features` (açık olanlar) ve etiketleri verir; kilitli bölüm kilit kartı gösterir.
"""
from __future__ import annotations

from typing import Any, Callable

from app.config import PLAN_FEATURE_LABELS, feature_enabled, get_plan_features, get_plan_upgrade_url


class PlanFeatureDisabled(Exception):
    def __init__(self, feature: str):
        self.feature = feature
        label = PLAN_FEATURE_LABELS.get(feature, feature)
        self.message = f"{label} mevcut planınızda yok. Planınızı abonelik hesabınızdan yükseltebilirsiniz."
        super().__init__(self.message)


def ensure_feature(feature: str) -> None:
    if not feature_enabled(feature):
        raise PlanFeatureDisabled(feature)


def require_feature(feature: str) -> Callable[[], None]:
    """FastAPI bağımlılığı (Depends) olarak kullanılır."""
    if feature not in PLAN_FEATURE_LABELS:
        raise ValueError(f"Bilinmeyen plan özelliği: {feature}")

    def dependency() -> None:
        ensure_feature(feature)

    return dependency


def panel_context() -> dict[str, Any]:
    return {
        "plan_features": sorted(get_plan_features()),
        "plan_feature_labels": PLAN_FEATURE_LABELS,
        "plan_upgrade_url": get_plan_upgrade_url(),
    }
