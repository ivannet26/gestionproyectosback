from django.conf import settings
from django.db import models

FINAL_ROLES = ("ADMINISTRADOR", "TRABAJADOR")


class AuthToken(models.Model):
    PURPOSES = (("access", "Access"), ("refresh", "Refresh"), ("activation", "Activation"), ("reset", "Reset"))
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_constraint=False)
    digest = models.CharField(max_length=64, unique=True)
    purpose = models.CharField(max_length=16, choices=PURPOSES)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "auth_token"
        indexes = [models.Index(fields=["user", "purpose", "consumed_at"])]


class RecoveryRequest(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_constraint=False)
    requested_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolved_recoveries", db_constraint=False
    )

    class Meta:
        db_table = "auth_recovery_request"
        indexes = [models.Index(fields=["resolved_at", "requested_at"])]


class AuthThrottle(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    failures = models.PositiveIntegerField(default=0)
    window_started_at = models.DateTimeField()
    blocked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "auth_throttle"


class Invitation(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, db_constraint=False)
    token = models.ForeignKey(AuthToken, on_delete=models.SET_NULL, null=True)
    email_digest = models.CharField(max_length=64)
    delivery_status = models.CharField(max_length=16, default="pending")
    provider_message_id = models.CharField(max_length=128, blank=True)
    last_attempt_at = models.DateTimeField(null=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.DO_NOTHING, related_name="issued_invitations", db_constraint=False
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "auth_invitation"


class MigrationBackup(models.Model):
    key = models.CharField(max_length=80, primary_key=True)
    payload = models.JSONField()

    class Meta:
        db_table = "auth_migration_backup"
