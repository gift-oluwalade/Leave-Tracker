from typing import Any

from django.db import models

from .models import AuditLog


def log_action(actor, action: str, obj: models.Model, **details: Any) -> AuditLog:
    """Record one audit row. Call inside the same transaction as the change it describes."""
    if action not in AuditLog.Action.values:
        raise ValueError(f"Unknown audit action: {action!r}")
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        action=action,
        entity_type=obj._meta.label_lower,
        entity_id=str(obj.pk),
        details=details,
    )
