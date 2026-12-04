import { Link } from "react-router-dom";
import usePageMeta from "../../components/usePageMeta";
import { AI_TRAINING_SOURCES, SOURCES } from "../../site";

function SourceTable({ rows }) {
  return (
    <div className="card table-wrap">
      <table className="data-table">
        <thead><tr><th>Kaynak</th><th>Sahibi</th><th>Lisans</th><th>FamSecur'da ne için</th></tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.name}>
              <td data-label="Kaynak">
                <b>{s.name}</b>
                <br />
                <a href={s.url} target="_blank" rel="noreferrer" className="small">{s.url.replace(/^https:\/\//, "")}</a>
              </td>
              <td data-label="Sahibi">{s.owner}</td>
              <td data-label="Lisans">
                {s.licenseUrl ? <a href={s.licenseUrl} target="_blank" rel="noreferrer">{s.license}</a> : <b>{s.license}</b>}
                {s.licenseNote && <div className="muted small">{s.licenseNote}</div>}
              </td>
              <td data-label="FamSecur'da ne için">{s.use}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Sources() {
  usePageMeta();
  return (
    <section className="section page">
      <div className="container legal">
        <span className="eyebrow">Kaynaklar</span>
        <h1>Kaynaklar ve lisanslar</h1>
        <p>
          FamSecur'un engellediği alan adlarının büyük kısmı, bu alanda yıllardır emek veren kişilerin, kurumların ve
          açık kaynak toplulukların yayımladığı listelerden gelir. Bu sayfa her listenin sahibini, lisansını ve
          FamSecur'da ne için kullanıldığını gösterir.
        </p>

        <h2>Listeleri nasıl kullanıyoruz?</h2>
        <ul>
          <li>
            Listeler kaynağın kendi adresinden <b>olduğu gibi indirilir</b>. İçerikleri değiştirilmez ve listelere
            kayıt eklenmez.
          </li>
          <li>
            İndirilen dosyadan yalnızca alan adı satırları okunur. Reklam engelleyici biçimindeki listelerde yalnızca
            alan adının tamamını engelleyen <code>||alan-adi.com^</code> kuralları alınır; <code>com.tr</code> gibi
            uzantının tamamını kapsayan kayıtlar ve 50 MB'ı aşan dosyalar güvenlik için alınmaz.
          </li>
          <li>Listeler her gün kaynağından yenilenir. Bir güncelleme başarısız olursa önceki sürüm kullanılmaya devam eder.</li>
          <li>
            Bir site yanlışlıkla engellendiyse ebeveyn kendi beyaz listesiyle açabilir. Listedeki bir hatayı
            düzeltmek için en doğru yer listenin kendi sahibidir.
          </li>
        </ul>

        <h2>Engel listeleri</h2>
        <SourceTable rows={SOURCES} />

        <h2>Yapay zekâ modelinin eğitim verisi</h2>
        <p>
          Hiçbir listede olmayan sitelere uyarı veren yapay zekâ risk modeli aşağıdaki verilerle eğitildi. Bu listeler
          engellemede kullanılmaz ve dağıtılmaz; yalnızca model eğitilirken indirilir. Riskli örneklerin bir kısmı
          ayrıca yukarıdaki Resmî Kumar Alan Adı Havuzu'ndan gelir.
        </p>
        <SourceTable rows={AI_TRAINING_SOURCES} />

        <h2>Lisansı doğrulanamayanlar</h2>
        <p>
          Lisans sütununda "Doğrulanamadı" yazan kaynaklar, yeniden kullanım için açık bir lisans veya koşul
          yayımlamıyor ya da yayımladıkları lisansın türü tam olarak belirlenemedi. Bu kaynakların sahipleri bir
          kullanım koşulu belirtirse bu sayfa güncellenir. Sorularınız için <Link to="/iletisim">bize yazın</Link>.
        </p>
      </div>
    </section>
  );
}
