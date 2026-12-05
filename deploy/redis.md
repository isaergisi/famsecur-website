# Redis (hız sınırı sayaçları)

FamSecur Redis'i yalnızca hız sınırı sayaçları için kullanır; kalıcı veri tutmaz. Üretimde
(`DJANGO_DEBUG=0`) `REDIS_URL` zorunludur (bkz. README, "Hız sınırları" ve "Üretim notları").

## Yalnızca yerelde dinlesin, şifre istesin

Redis'i Django ile aynı sunucuda çalıştırın ve dışarıya açmayın. `/etc/redis/redis.conf`:

```conf
bind 127.0.0.1 -::1          # yalnızca yerel bağlantılar; 0.0.0.0 YAZMAYIN
protected-mode yes
port 6379
# Şifre: python -c "import secrets; print(secrets.token_urlsafe(48))"
requirepass <uzun-rastgele-sifre>
# Sayaçlar kaybolsa sorun olmaz; diske yazmaya gerek yok.
save ""
appendonly no
maxmemory 64mb
maxmemory-policy volatile-ttl
```

`requirepass` yerine ACL ile yalnızca gereken komutlara izin veren ayrı bir kullanıcı da
tanımlayabilirsiniz (Redis 6+):

```conf
user default off
user famsecur on ><uzun-rastgele-sifre> ~famsecur:* +@read +@write +@keyspace -@dangerous
```

Bu durumda URL'de kullanıcı adı da yer alır: `redis://famsecur:<sifre>@127.0.0.1:6379/0`.
Redis başka bir sunucudaysa bağlantıyı TLS ile kurun (`rediss://`) ve güvenlik duvarında
yalnızca uygulama sunucusuna izin verin.

`sudo systemctl restart redis-server` sonrası `redis-cli -a '<sifre>' ping` → `PONG`.

## Ortam dosyası

`REDIS_URL` şifreyi içerdiği için ortam dosyasını yalnızca uygulama kullanıcısı okuyabilmeli:

```bash
# /srv/famsecur/.env
REDIS_URL=redis://:<uzun-rastgele-sifre>@127.0.0.1:6379/0

sudo chown famsecur:famsecur /srv/famsecur/.env
sudo chmod 600 /srv/famsecur/.env
```

## Redis düşerse

Site çalışmaya devam eder ama hız sınırları (parola denemesi koruması dâhil) Redis gelene kadar
devre dışıdır; her istek `config.throttling` logger'ına ERROR yazar. Bu satır için alarm kurun ve
Redis'i `Restart=always` ile çalıştırın (bkz. README, "Hız sınırları").
