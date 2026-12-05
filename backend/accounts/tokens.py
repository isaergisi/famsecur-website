"""Kullanıcının token_version değerini taşıyan JWT'ler (FS-004).

Erişim ve yenileme anahtarlarına `token_version` claim'i konur; kimlik doğrulamada ve yenilemede
kullanıcının güncel değeriyle karşılaştırılır (accounts.authentication). Şifre değişince ya da hesap
pasifleştirilince değer artar ve o ana kadar verilmiş bütün anahtarlar, erişim anahtarları dâhil, hemen
geçersiz olur. Bu garanti kurulu simplejwt sürümünün kara listeyi nasıl doldurduğuna bağlı değildir.
"""

from rest_framework_simplejwt.tokens import RefreshToken

TOKEN_VERSION_CLAIM = "token_version"


class VersionedRefreshToken(RefreshToken):
    @classmethod
    def for_user(cls, user):
        token = super().for_user(user)
        # Erişim anahtarı (token.access_token) bu claim'i yenileme anahtarından kopyalar.
        token[TOKEN_VERSION_CLAIM] = user.token_version
        return token


def token_matches_user(token, user) -> bool:
    """Anahtarın claim'i kullanıcının güncel token_version'ına eşit mi? Claim'i olmayan (bu değişiklikten
    önce verilmiş) anahtarlar eşleşmez."""
    return token.get(TOKEN_VERSION_CLAIM) == user.token_version
