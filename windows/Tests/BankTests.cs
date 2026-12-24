using BotApp.Core;
using Xunit;

namespace BotApp.Tests;

public class NumTests
{
    private static string Plain(string? s) => (s ?? "null").Replace('\u00A0', ' ');

    [Fact]
    public void NumbersLikeInBot()
    {
        Assert.Equal("41.45", Num.Rate(41.4501m));
        Assert.Equal("0.2875", Num.Rate(0.28751m));
        Assert.Equal("1 234 567.50", Plain(Num.Money(1234567.5m)));
        Assert.Equal("-1 000", Plain(Num.Money(-1000, 0)));
        Assert.Equal("0.00001234", Num.Coin(0.000012341m));
        Assert.Equal("0.5123", Num.Coin(0.51234m));
        Assert.Equal("98 000.00", Plain(Num.Coin(98000)));
        Assert.Equal("▲0.15", Num.Change(0.15m));
        Assert.Equal("▼0.0021", Num.Change(-0.0021m));
        Assert.Equal("▼1.20%", Num.Change(-1.2m, "%"));
        Assert.Null(Num.Change(0));
        Assert.Null(Num.Change(null));
    }

    [Fact]
    public void KyivTime()
    {
        var at = DateTimeOffset.Parse("2026-12-22T22:30:00Z");
        Assert.Equal("00:30", Num.Time(at, at));
        Assert.Equal("23.12 00:30", Num.Time(at, at.AddDays(1)));
        Assert.Equal("23.12.2026", Num.Date("2026-12-23T10:00:00+02:00"));
        Assert.Equal("??", Num.Date("??"));
    }

    [Fact]
    public void Amounts()
    {
        Assert.Equal(1000.50m, Num.Amount(" 1 000,50 "));
        foreach (var bad in new[] { "", "0", "-5", "1.2.3", "abc", "1e9", "1234567890123", "." }) Assert.Null(Num.Amount(bad));
        Assert.Equal((4100m, 4200m), Num.Convert(100, 41, 42, inUah: false));   // продаю 100 USD: банк покупает по 41
        Assert.Equal((105m, 100m), Num.Convert(4200, 40, 42, inUah: true));
        Assert.Null(Num.Convert(1, 0, 42, inUah: true));
    }
}

public class RulesTests
{
    [Fact]
    public void Axis()
    {
        foreach (var (lo, hi) in new[] { (41.0, 42.0), (41.37, 41.41), (0.2801, 0.2899), (12000.0, 98000.0) })
        {
            var t = Rules.Ticks(lo, hi);
            Assert.InRange(t.Count, 2, 6);
            Assert.All(t, x => Assert.InRange(x, lo - 1e-9, hi + 1e-9));
        }
        Assert.Equal([5.0], Rules.Ticks(5, 5));
    }

    [Fact]
    public void ValueHoldsUntilNextPoint()
    {
        var l = new Line("x", [[100, 1], [200, 2]]);
        Assert.Null(Rules.At(l, 99));
        Assert.Equal(1.0, Rules.At(l, 199));
        Assert.Equal(2.0, Rules.At(l, 500));
    }

    [Fact]
    public void MarksAndRange()
    {
        List<AlertItem> alerts = [new(1, Kind: "cash", Ccy: "USD", Side: "buy", Target: 42.0m), new(2, Kind: "cash", Ccy: "USD", Side: "sale", Target: 42.00m),
            new(3, Kind: "best_cash", Ccy: "USD", Side: "buy", Target: 40), new(4, Kind: "best_cash", Ccy: "USD", Side: "sale", Target: 41), new(5, Kind: "cash", Ccy: "USD")];
        Assert.Equal([42m], Rules.Marks(alerts, "cash", "USD"));
        Assert.Equal([41m], Rules.Marks(alerts, Rules.AllCash, "USD"));   // на общем графике только продажа
        Assert.Empty(Rules.Marks(alerts, "cash", "EUR"));
        Assert.Equal((41.0, 42.5), Rules.PlotRange(41, 42, [42.5, 90]));   // далёкий порог не сплющивает линию
    }

    [Fact]
    public void MineFirst()
    {
        List<Rate> all = [new("USD"), new("EUR"), new("PLN")];
        var (top, rest) = Rules.SplitMine(all, ["PLN", "USD"]);
        Assert.Equal(["USD", "PLN"], top.Select(r => r.Code));
        Assert.Equal(["EUR"], rest.Select(r => r.Code));
        Assert.Empty(Rules.SplitMine(all, ["JPY"]).Others);
    }

    [Fact]
    public void PlanSaysDirection()
    {
        Assert.Contains("поднимется до 42.50", Rules.Plan(42.5m, 41, false));
        Assert.Contains("опустится до 40.00", Rules.Plan(40, 41, false));
        Assert.Contains("на 1.5%", Rules.Plan(1.5m, null, true));
        Assert.Null(Rules.Plan(41, 41.0m, false));
        Assert.Null(Rules.Plan(41, null, false));
    }
}

public class DigestTests
{
    private static readonly BankSettings S = new(new Daily("08:00", false, ["cash", "nbu"], ["USD"], [new("cash", "Приват"), new("nbu", "НБУ"), new("metals", "Металлы")], ["USD", "EUR"]), [23, 8]);

    [Fact]
    public void SendsOnlyChanged()
    {
        Assert.Empty(new DigestDraft(S).Changes());
        var d = new DigestDraft(S) { Weekdays = true, QuietOn = false };
        Assert.True(DigestDraft.Toggle(d.Sources, "metals", true));
        Assert.True(DigestDraft.Toggle(d.Sources, "cash", false));
        Assert.False(DigestDraft.Toggle(d.Ccys, "USD", false));   // последнюю валюту не убрать
        Assert.Equal("""{"weekdays":true,"digest_sources":["nbu","metals"],"quiet":null}""", System.Text.Encoding.UTF8.GetString(Json.Write(d.Changes())));
        Assert.Equal([new("daily_time", null)], new DigestDraft(S) { On = false }.Changes());
        Assert.NotNull(new DigestDraft(S) { From = 8 }.Error);
        Assert.Equal("09:00", new DigestDraft(new()) { On = true }.Changes()["daily_time"]);
    }
}

public class BankApiTests
{
    [Fact]
    public async Task ReadsNumbersFromStrings()
    {
        using var bot = new FakeBot
        {
            Answer = p => p switch
            {
                "GET /rates?source=cash" => (200, """{"source":{"id":"cash","title":"ПриватБанк, наличные"},"updated_at":"2026-12-24T10:00:00+02:00","stale":false,"rates":[{"ccy":"USD","name":"доллар","flag":"🇺🇸","base":"UAH","buy":"41.4","sale":"42","change":"-0.05"}],"next":null}"""),
                "GET /crypto" => (200, """{"coins":[{"code":"PEPE","name":"Pepe","usd":"0.0000123","uah":null,"change_24h":"3.1"}]}"""),
                "GET /compare?ccy=USD&kind=cash" => (200, """{"ccy":"USD","nbu":"41.5","rows":[{"source":{"id":"cash"},"bank_title":"ПриватБанк","buy":null,"sale":null}],"best":{"buy_from":["cash"],"buy_rate":"42","sell_to":["cash"],"sell_rate":"41.4"}}"""),
                "GET /chart?source=cash&ccy=USD&days=30" => (200, """{"source":"cash","ccy":"USD","days":30,"start":1,"end":9,"since":null,"series":[{"label":"Продажа","points":[[1,41.5],[5,42]]}]}"""),
                _ => (404, "{}"),
            },
        };
        var r = (await bot.Api().Rates("cash")).Rates!.Single();
        Assert.Equal(("USD", 41.4m, 42m, -0.05m), (r.Code, r.Buy, r.Sale, r.Change!.Value));
        var c = (await bot.Api().Crypto()).Coins!.Single();
        Assert.Equal((0.0000123m, null, 3.1m), (c.Usd, c.Uah, c.Change));
        var x = await bot.Api().Compare("USD", "cash");
        Assert.Equal(42m, x.Best!.BuyRate);
        Assert.Null(x.Rows!.Single().Buy);
        Assert.Equal(42, Rules.At((await bot.Api().Chart("cash", "USD", 30)).Series!.Single(), 6));
    }

    [Fact]
    public async Task SendsAlertAndExplainsRefusal()
    {
        using var bot = new FakeBot { Answer = _ => (200, """{"alerts":[{"id":3,"label":"USD ≥ 43","target":"43"}],"quiet":[23,8]}""") };
        var s = await bot.Api().AddAlert(new("best_cash", "USD", "buy"), "43");
        Assert.Equal("""{"kind":"best_cash","ccy":"USD","side":"buy","threshold":"43"}""", bot.LastBody);
        Assert.Equal(43m, s.Alerts!.Single().Target);
        Assert.Equal([23, 8], s.Quiet!);
        bot.Answer = _ => (400, """{"error":"already_reached"}""");
        Assert.StartsWith("Курс уже такой", (await Assert.ThrowsAsync<ApiError>(() => bot.Api().DeleteAlert(3))).Message);
        bot.Answer = _ => (503, """{"error":"source_unavailable"}""");
        Assert.StartsWith("Банк или сервис", (await Assert.ThrowsAsync<ApiError>(() => bot.Api().Metals())).Message);
    }
}
