"""seed_demo ve seed_families için ortak koruma: üretimde (DEBUG kapalıyken) bilinen şifreli
demo hesapları --force verilmeden oluşturulmaz."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class DemoDataCommand(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="DEBUG kapalıyken (üretimde) de çalıştırır. Herkesin bildiği şifrelerle hesap oluşturur.",
        )

    def check_environment(self, force):
        if settings.DEBUG:
            return
        if not force:
            raise CommandError(
                f"{self.command_name} yalnızca geliştirme ortamı içindir: DEBUG kapalı olduğu için demo hesap "
                "oluşturulmadı. Bu hesapların şifreleri herkese açıktır. Yine de çalıştırmak "
                "istiyorsanız --force ekleyin."
            )
        self.stderr.write(self.style.WARNING(
            f"UYARI: {self.command_name} DEBUG kapalıyken --force ile çalıştırılıyor. Oluşturulan hesapların şifreleri "
            "herkese açıktır; işiniz bitince bu hesapları silin ya da şifrelerini değiştirin."
        ))

    @property
    def command_name(self):
        return self.__module__.rsplit(".", 1)[-1]
