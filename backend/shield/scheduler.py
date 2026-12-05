"""Günlük bakım görevleri: tehdit listelerini yenileme ve süresi dolan engel olaylarını silme.

Sunucu çalışırken arka planda bir iş parçacığı saatte bir uyanır:
- "Adresten otomatik güncelle" işaretli her aktif kaynak, son başarılı
  güncellemesinin üzerinden 24 saat geçtiyse yenilenir. Başarısız olursa eski
  liste korunur ve 6 saat sonra yeniden denenir.
- Her ailenin saklama süresi dolan engel olayları silinir.

Yöneticinin "Şimdi güncelle" düğmesi ve ``python manage.py refresh_sources``
komutu bu zamanlamadan bağımsız olarak her zaman çalışır.

Açma/kapama: ``runserver`` ile kendiliğinden başlar. Başka bir sunucuda
(gunicorn vb.) ``FAMSECUR_AUTO_UPDATE=1``, tamamen kapatmak için
``FAMSECUR_AUTO_UPDATE=0`` ortam değişkeni kullanılır.

Tek süreç: Birden fazla gunicorn worker'ı açıksa görevleri yalnızca dosya
kilidini (``FAMSECUR_SCHEDULER_LOCK``, varsayılan ``backend/var/famsecur-scheduler.lock``) alan
süreç çalıştırır. Kilit herkesin yazabildiği geçici klasörde (/tmp) tutulmaz: orada yerel bir
kullanıcı dosyayı önceden açıp kilidi tutarak liste güncellemesini ve olay temizliğini durdurabilirdi. Diğerleri her uyanışta
kilidi yeniden dener; kilit sahibi süreç kapanırsa görevi onlardan biri devralır.
Kilit Linux/macOS'ta ``fcntl``, Windows'ta ``msvcrt`` ile alınır; ikisi de
yoksa kilitsiz çalışılır.
"""

import logging
import os
import sys
import threading
import time
from datetime import timedelta

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # Linux/macOS
    msvcrt = None

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)

REFRESH_EVERY = timedelta(hours=24)
RETRY_AFTER_FAILURE = timedelta(hours=6)
WAKE_SECONDS = 3600
FIRST_RUN_DELAY_SECONDS = 60

_failed_at: dict[int, object] = {}
_started = False
_lock_handle = None  # kilit dosyası süreç boyunca açık kalır; kapanınca kilit bırakılır

NO_LOCK = object()  # kilit mekanizması olmayan sistemlerde "kilit alındı" yerine döner


def default_lock_path() -> str:
    return os.path.join(settings.BASE_DIR, "var", "famsecur-scheduler.lock")


def lock_path() -> str:
    return os.environ.get("FAMSECUR_SCHEDULER_LOCK") or default_lock_path()


def prepare_lock_directory(path: str) -> bool:
    """Varsayılan kilit dizinini (backend/var) yalnızca sahibine açık olarak oluşturur. Ortam değişkeniyle
    verilen dizin yoksa oluşturulmaz (yanlış yazılmış olabilir); anlaşılır bir hata loglanır."""
    directory = os.path.dirname(path)
    if path == default_lock_path():
        os.makedirs(directory, mode=0o700, exist_ok=True)
        return True
    if not os.path.isdir(directory):
        logger.error(
            "Zamanlayıcı kilit dizini yok (%s); görevler bu süreçte çalışmayacak. FAMSECUR_SCHEDULER_LOCK'u var olan "
            "ve uygulamaya ait bir dizine ayarlayın (ör. systemd RuntimeDirectory ile /run/famsecur/scheduler.lock).",
            directory,
        )
        return False
    return True


def try_lock(path: str):
    """Dosya kilidini beklemeden almayı dener. Alınırsa açık dosyayı (ya da kilit mekanizması yoksa
    ``NO_LOCK``) döndürür; kilit başka bir süreçteyse ``None`` döner."""
    # Yanlış pozitif: iki farklı modülün (fcntl, msvcrt) yüklenemediği denetleniyor, aynı ifade değil.
    if fcntl is None and msvcrt is None:  # nosemgrep: identical-is-comparison
        return NO_LOCK
    handle = open(path, "a+b")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def holds_lock() -> bool:
    """Bu süreç görev kilidine sahipse ya da kilidi şimdi alabildiyse True."""
    global _lock_handle
    if _lock_handle is None:
        path = lock_path()
        try:
            if prepare_lock_directory(path):
                _lock_handle = try_lock(path)
        except OSError:
            logger.exception("Zamanlayıcı kilit dosyası açılamadı")
    return _lock_handle is not None


def refresh_due_sources(now=None) -> list[str]:
    """Güncelleme zamanı gelen kaynakları yeniler; yenilenen kaynak adlarını döndürür."""
    from .fetchers import refresh_source
    from .models import ThreatSource

    now = now or timezone.now()
    refreshed = []
    for source in ThreatSource.objects.filter(is_active=True, auto_update=True):
        if source.last_fetched_at and now - source.last_fetched_at < REFRESH_EVERY:
            continue
        failed_at = _failed_at.get(source.id)
        if failed_at and now - failed_at < RETRY_AFTER_FAILURE:
            continue
        try:
            refresh_source(source)
            _failed_at.pop(source.id, None)
            refreshed.append(source.name)
        except Exception:  # eski liste korunur, hata kaynağa yazılmıştır
            _failed_at[source.id] = now
            logger.warning("Otomatik güncelleme başarısız: %s", source.name)
    return refreshed


def prune_all_families() -> int:
    """Tüm ailelerde saklama süresi dolan engel olaylarını siler."""
    from .models import Family
    from .services import prune_events

    return sum(prune_events(family) for family in Family.objects.select_related("policy"))


def run_daily_tasks() -> None:
    close_old_connections()
    try:
        refresh_due_sources()
        prune_all_families()
    except Exception:
        logger.exception("Günlük bakım görevi çalışmadı")
    finally:
        close_old_connections()


def _loop() -> None:
    time.sleep(FIRST_RUN_DELAY_SECONDS)  # nosemgrep: arbitrary-sleep (arka plan iş parçacığının bilinçli beklemesi)
    while True:
        if holds_lock():
            run_daily_tasks()
        time.sleep(WAKE_SECONDS)  # nosemgrep: arbitrary-sleep (zamanlayıcının uyanma aralığı)


def should_start() -> bool:
    flag = os.environ.get("FAMSECUR_AUTO_UPDATE", "")
    if flag == "0":
        return False
    if flag == "1":
        return True
    # runserver otomatik yeniden yüklemede iki süreç açar; yalnızca asıl sunucu sürecinde başlat.
    return len(sys.argv) > 1 and sys.argv[1] == "runserver" and os.environ.get("RUN_MAIN") == "true"


def start() -> None:
    global _started
    if _started or not should_start():
        return
    _started = True
    threading.Thread(target=_loop, name="famsecur-gunluk-bakim", daemon=True).start()
