"""Yönetici işlemleri için denetim kaydı (FS-007).

Kayıtlar "famsecur.audit" logger'ına yazılır (LOGGING, standart hata). Kişisel veri olarak yalnızca
kullanıcı kimliği ve e-posta yazılır; şifre, anahtar ya da istek gövdesi yazılmaz.
"""

import logging

from django.utils import timezone

logger = logging.getLogger("famsecur.audit")


def user_target(user) -> str:
    return f"user:{user.pk}:{user.email}"


def audit(request, action, target, level=logging.INFO, **details):
    """Kim (actor), hangi işlem (action), hangi hedef (target), ne zaman (time) ve varsa sonuç."""
    actor = request.user
    extra = "".join(f" {key}={value}" for key, value in details.items())
    logger.log(
        level, "Yönetici işlemi: action=%s actor_id=%s actor_email=%s target=%s time=%s%s",
        action, actor.pk, actor.email, target, timezone.now().isoformat(timespec="seconds"), extra,
    )
