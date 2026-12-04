"""Otomatik güncellenen tehdit kaynaklarını adreslerinden yeniler: python manage.py refresh_sources

"Adresten otomatik güncelle" işaretli ve aktif tüm kaynaklar için kaynak
adresinden alan adlarını çeker. Bir kaynak başarısız olursa onun eski listesi
korunur, diğerleri güncellenmeye devam eder. Ardından saklama süresi dolan
engel olaylarını da siler (``--no-prune`` ile atlanır); böylece arka plan
zamanlayıcısı kapalıyken (``FAMSECUR_AUTO_UPDATE=0``) günlük bakımın tamamı bu
komutla yapılır. Düzenli çalıştırmak için Windows Görev Zamanlayıcı'ya, cron'a
veya systemd timer'a eklenebilir.
"""

from django.core.management.base import BaseCommand

from shield.fetchers import DEFAULT_TIMEOUT, refresh_source
from shield.models import ThreatSource
from shield.scheduler import prune_all_families


class Command(BaseCommand):
    help = "Otomatik güncellenen tehdit kaynaklarını kaynak adreslerinden yeniler."

    def add_arguments(self, parser):
        parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="İstek başına zaman aşımı, saniye")
        parser.add_argument("--no-prune", action="store_true", help="Saklama süresi dolan engel olaylarını silme")

    def handle(self, *args, timeout, no_prune, **options):
        self.refresh(timeout)
        if not no_prune:
            self.stdout.write(f"Saklama süresi dolan {prune_all_families()} engel olayı silindi.")

    def refresh(self, timeout):
        sources = ThreatSource.objects.filter(is_active=True, auto_update=True)
        if not sources:
            self.stdout.write("Otomatik güncellenecek aktif kaynak yok.")
            return
        failed = 0
        for source in sources:
            try:
                count = refresh_source(source, timeout=timeout)
                self.stdout.write(self.style.SUCCESS(f"✓ {source.name}: {count} alan adı alındı"))
            except Exception as exc:
                failed += 1
                self.stdout.write(self.style.ERROR(f"✗ {source.name}: güncellenemedi, eski liste korundu. {source.last_fetch_error}"))
        if failed:
            self.stdout.write(self.style.WARNING(f"{failed} kaynak güncellenemedi."))
