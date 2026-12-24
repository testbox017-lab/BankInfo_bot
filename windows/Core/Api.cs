using System.Text.Json.Serialization;

namespace BotApp.Core;

// Ответы API бота BankInfo (bot/api.py, /api/v1/…). Суммы и курсы приходят строками: «41.6».

public record Src(string Id = "", string Title = "", string Short = "", string Bank = "", string Kind = "", bool Reference = false);
public record Bank(string Id = "", string Title = "", List<Src>? Sources = null);
public record Ccy([property: JsonPropertyName("ccy")] string Code = "", string Name = "", string Flag = "");

/// <summary>Справочник: банки и их курсы, валюты сравнения, периоды графиков.</summary>
public record Catalog(List<Bank>? Banks = null, List<Ccy>? Compare = null, List<int>? Periods = null)
{
    [JsonIgnore] public IEnumerable<Src> Sources => (Banks ?? []).SelectMany(b => b.Sources ?? []);
}

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record Rate([property: JsonPropertyName("ccy")] string Code = "", string Name = "", string Flag = "", string Base = "UAH",
    decimal Buy = 0, decimal Sale = 0, decimal? Change = null)
{
    /// <summary>Один курс без покупки и продажи (НБУ).</summary>
    [JsonIgnore] public bool Single => Buy == Sale;
}

public record NextRates(string Date = "", List<Rate>? Rates = null);
public record RatesResp(Src? Source = null, string? UpdatedAt = null, bool Stale = false, List<Rate>? Rates = null, NextRates? Next = null);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record CompareRow(Src? Source = null, string BankTitle = "", decimal? Buy = null, decimal? Sale = null, string? UpdatedAt = null, bool Stale = false);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record Best(List<string>? BuyFrom = null, decimal BuyRate = 0, List<string>? SellTo = null, decimal SellRate = 0);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record CompareResp([property: JsonPropertyName("ccy")] string Code = "", decimal? Nbu = null, List<CompareRow>? Rows = null, Best? Best = null);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record Metal(string Code = "", string Name = "", decimal Ounce = 0, decimal Gram = 0, string Date = "");
public record MetalsResp(string? UpdatedAt = null, bool Stale = false, List<Metal>? Metals = null);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record Coin(string Code = "", string Name = "", decimal Usd = 0, decimal? Uah = null, [property: JsonPropertyName("change_24h")] decimal? Change = null);
public record CryptoResp(string? UpdatedAt = null, bool Stale = false, List<Coin>? Coins = null);

/// <summary>Points — пары [время unix, курс].</summary>
public record Line(string Label = "", List<double[]>? Points = null);
public record ChartResp(string Source = "", string Ccy = "", int Days = 0, long Start = 0, long End = 0, string? Since = null, List<Line>? Series = null);

/// <summary>Уведомление о курсе. Once — сработает один раз; Night — сработало в тихие часы и ждёт утра.</summary>
[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record AlertItem(int Id = 0, string Group = "", string Label = "", bool Once = false, bool Night = false,
    string Kind = "", string Ccy = "", string Side = "", decimal? Target = null);

public record Option(string Id = "", string Title = "");
public record AssetCode(string Code = "", string Title = "");
public record Asset(string Kind = "", string Title = "", string Unit = "", List<AssetCode>? Codes = null);
public record BestKind(string Kind = "", string Title = "");
public record Daily(string? Time = null, bool Weekdays = false, List<string>? Sources = null, List<string>? Ccys = null,
    List<Option>? SourceOptions = null, List<string>? CcyOptions = null);

public record BankSettings(Daily? Daily = null, int[]? Quiet = null, List<AlertItem>? Alerts = null, List<Asset>? Assets = null,
    List<BestKind>? Best = null, List<string>? BestCcys = null);

[JsonNumberHandling(JsonNumberHandling.AllowReadingFromString)]
public record ValueResp(decimal Value = 0);

/// <summary>За чем следит уведомление: Kind — id источника, best_cash, best_card, metal или crypto; Side — sale или buy.</summary>
public record AlertTarget(string Kind, string Ccy, string Side);

public partial class BotApi
{
    public Task<Catalog> Catalog(CancellationToken ct = default) => Get<Catalog>("/sources", ct: ct);
    public Task<RatesResp> Rates(string source, CancellationToken ct = default) => Get<RatesResp>("/rates?source=" + E(source), ct: ct);
    public Task<CompareResp> Compare(string ccy, string kind, CancellationToken ct = default) => Get<CompareResp>($"/compare?ccy={E(ccy)}&kind={E(kind)}", ct: ct);
    public Task<MetalsResp> Metals(CancellationToken ct = default) => Get<MetalsResp>("/metals", ct: ct);
    public Task<CryptoResp> Crypto(CancellationToken ct = default) => Get<CryptoResp>("/crypto", ct: ct);
    public Task<ChartResp> Chart(string source, string ccy, int days, CancellationToken ct = default) =>
        Get<ChartResp>($"/chart?source={E(source)}&ccy={E(ccy)}&days={days}", wait: WaitLong, ct: ct);

    public Task<BankSettings> Settings(CancellationToken ct = default) => Get<BankSettings>("/settings", ct: ct);
    public Task<BankSettings> Save(Dictionary<string, object?> changes) => Post<BankSettings>("/settings", changes);
    public async Task<decimal> AlertValue(AlertTarget t, CancellationToken ct = default) =>
        (await Get<ValueResp>($"/alerts/value?kind={E(t.Kind)}&ccy={E(t.Ccy)}&side={t.Side}", keep: false, ct: ct).ConfigureAwait(false)).Value;

    /// <param name="threshold">«42.5» — один раз, когда курс дойдёт; «1.5%» — каждое изменение.</param>
    public Task<BankSettings> AddAlert(AlertTarget t, string threshold) => Post<BankSettings>("/alerts", new { t.Kind, t.Ccy, t.Side, threshold });
    public Task<BankSettings> DeleteAlert(int id) => Post<BankSettings>("/alerts/delete", new { id });

    private static partial string? ExplainOwn(int code, string err) => err switch
    {
        "source_unavailable" => "Банк или сервис сейчас не отвечает. Попробуйте чуть позже.",
        "already_reached" => "Курс уже такой или выгоднее. Выберите другой порог.",
        "bad_threshold" => "Порог: число, например 41.85, или процент до 50.",
        "bad_quiet" => "Начало и конец тихих часов должны отличаться.",
        _ when code == 400 => "Бот не принял запрос. Проверьте, нет ли обновления приложения.",
        _ => null,
    };
}
