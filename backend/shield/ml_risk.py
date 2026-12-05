"""Eğitilmiş yapay zekâ modeliyle alan adı risk tahmini.

Model ``ml/train_risk_model.py`` ile eğitilir ve ``ml/model/domain_risk.joblib``
dosyasına kaydedilir. Burada yalnızca dosya bir kez belleğe yüklenir ve
tahmin yapılır; eğitim sunucuda çalışmaz.

Bu tahmin bir **uyarıdır**, engel kararı değildir: kesin engel kararını
açıklanabilir karar motoru (``classifier.py``) ve alan adı listeleri verir.

joblib dosyası aslında pickle'dır ve açılırken içindeki kodu çalıştırabilir. Bu
yüzden model yüklenmeden önce dosyanın SHA-256 özeti beklenen değerle
karşılaştırılır; beklenen değer ``FAMSECUR_MODEL_SHA256`` ortam değişkeninden,
yoksa ``ml/model/domain_risk.sha256`` dosyasından gelir. Eşleşmezse model
yüklenmez, site yapay zekâ tahmini olmadan çalışır.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
import os
import re
from functools import lru_cache
from pathlib import Path

from .classifier import CATEGORY_LABELS

logger = logging.getLogger(__name__)

MODEL_PATH = Path(__file__).resolve().parent.parent / "ml" / "model" / "domain_risk.joblib"
MODEL_SHA256_PATH = MODEL_PATH.with_suffix(".sha256")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Bu puanın üzerindeki tahminler ebeveyne "dikkat" uyarısı olarak gösterilir.
WARNING_THRESHOLD = 60


def expected_model_sha256() -> str | None:
    """Beklenen özet: önce FAMSECUR_MODEL_SHA256, yoksa .sha256 dosyası. Yoksa ya da geçersizse ``None``."""
    value = os.environ.get("FAMSECUR_MODEL_SHA256", "").strip()
    origin = "FAMSECUR_MODEL_SHA256 ortam değişkeni"
    if not value:
        origin = MODEL_SHA256_PATH.name
        try:
            value = MODEL_SHA256_PATH.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            logger.error("Yapay zekâ risk modeli yüklenmedi: beklenen SHA-256 özeti yok (%s ya da "
                         "FAMSECUR_MODEL_SHA256).", MODEL_SHA256_PATH)
            return None
    value = value.lower()
    if not SHA256_RE.match(value):
        logger.error("Yapay zekâ risk modeli yüklenmedi: %s geçerli bir SHA-256 özeti değil (64 onaltılık karakter).",
                     origin)
        return None
    return value


@lru_cache(maxsize=1)
def load_model():
    """Modeli ilk kullanımda bir kez yükler. Yoksa, özeti tutmuyorsa ya da açılamazsa ``None`` döner
    (site çalışmaya devam eder)."""
    expected = expected_model_sha256()
    if expected is None:
        return None
    try:
        # Dosya bir kez okunur; özeti hesaplanan baytlar yüklenir (denetimle yükleme arasında dosya değiştirilemez).
        data = MODEL_PATH.read_bytes()
    except OSError as exc:
        logger.warning("Yapay zekâ risk modeli yüklenemedi: %s", exc)
        return None
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected):
        logger.error("Yapay zekâ risk modeli yüklenmedi: %s dosyasının SHA-256 özeti beklenenle eşleşmiyor; dosya "
                     "değiştirilmiş olabilir. Modeli yeniden eğittiyseniz özet dosyasını da güncelleyin.", MODEL_PATH.name)
        return None
    try:
        import joblib

        return joblib.load(io.BytesIO(data))
    except Exception as exc:  # scikit-learn kurulu değil, sürüm uyumsuz…
        logger.warning("Yapay zekâ risk modeli yüklenemedi: %s", exc)
        return None


def predict_risk(domain: str) -> dict | None:
    """Alan adı için ``{"risk": 0-100, "category": ..., "warning": bool}`` döner.

    Model yoksa veya alan adı çözümlenemezse ``None`` döner.
    """
    model = load_model()
    if model is None:
        return None
    from ml.features import model_text, registered_domain

    reg = registered_domain(domain)
    if not reg:
        return None
    probabilities = dict(zip(model.classes_, model.predict_proba([model_text(reg)])[0]))
    risk = round((1 - probabilities["clean"]) * 100)
    category = max((c for c in probabilities if c != "clean"), key=probabilities.get)
    return {
        "risk": risk,
        "category": category if risk >= 50 else None,
        "category_label": CATEGORY_LABELS[category] if risk >= 50 else None,
        "warning": risk >= WARNING_THRESHOLD,
        "analyzed_domain": reg,
    }
