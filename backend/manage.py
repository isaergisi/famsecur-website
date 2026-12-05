#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    # "manage.py test" ortam değişkeni gerektirmeden geliştirme ayarlarıyla (DJANGO_DEBUG=1, depodaki
    # geliştirme anahtarları) çalışır; DJANGO_DEBUG açıkça verilmişse ona dokunulmaz. Sunucu wsgi.py/asgi.py
    # ile açıldığı için bu dosyadan geçmez; DEBUG'ın varsayılanı orada ve diğer komutlarda kapalı kalır.
    # Ortam değişkeni bu süreçte ayarlandığı için testlerin başlattığı alt süreçler de onu devralır.
    if sys.argv[1:2] == ["test"]:
        os.environ.setdefault("DJANGO_DEBUG", "1")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
