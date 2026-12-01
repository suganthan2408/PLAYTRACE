from django.core.exceptions import ValidationError

from admin.models import AuditLog, BugReport


ALLOWED_STATUS_TRANSITIONS = {
    BugReport.Status.REPORTED: {
        BugReport.Status.REPORTED,
        BugReport.Status.TRIAGED,
        BugReport.Status.CLOSED,
    },
    BugReport.Status.TRIAGED: {
        BugReport.Status.TRIAGED,
        BugReport.Status.IN_PROGRESS,
        BugReport.Status.CLOSED,
        BugReport.Status.REPORTED,
    },
    BugReport.Status.IN_PROGRESS: {
        BugReport.Status.IN_PROGRESS,
        BugReport.Status.FIX_SUBMITTED,
        BugReport.Status.TRIAGED,
        BugReport.Status.CLOSED,
    },
    BugReport.Status.FIX_SUBMITTED: {
        BugReport.Status.FIX_SUBMITTED,
        BugReport.Status.IN_PROGRESS,
        BugReport.Status.VERIFIED,
        BugReport.Status.CLOSED,
    },
    BugReport.Status.VERIFIED: {
        BugReport.Status.VERIFIED,
        BugReport.Status.CLOSED,
        BugReport.Status.IN_PROGRESS,
    },
    BugReport.Status.CLOSED: {
        BugReport.Status.CLOSED,
        BugReport.Status.TRIAGED,
    },
}

ADMIN_STATUS_CHOICES = {
    BugReport.Status.REPORTED,
    BugReport.Status.TRIAGED,
    BugReport.Status.IN_PROGRESS,
    BugReport.Status.CLOSED,
}


def assert_status_transition(current, target):
    allowed = ALLOWED_STATUS_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValidationError(
            f"Status cannot change from {current} to {target}.",
        )


def record_audit(actor, action, target_type, target_id, details=""):
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        details=details[:500],
    )
