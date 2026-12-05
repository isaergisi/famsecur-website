from django.http import JsonResponse

NULL_CHARACTER_MESSAGE = "Sorgu parametrelerinde geçersiz karakter var."


class RejectNullCharactersMiddleware:
    """Sorgu parametresinde NUL (\\x00) karakteri olan isteği 400 ile reddeder (FS-009).

    PostgreSQL metin değerlerinde NUL'u kabul etmez; psycopg/Django ValueError fırlatır ve istek 500 ile
    biter (?search=, ?category=, ?action=, ?role=, ?status= gibi bütün metin filtreleri). JSON gövdedeki
    metinler DRF'nin CharField doğrulayıcısıyla zaten reddediliyor.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if any("\x00" in key or any("\x00" in value for value in values) for key, values in request.GET.lists()):
            return JsonResponse({"detail": NULL_CHARACTER_MESSAGE, "errors": {}}, status=400)
        return self.get_response(request)
