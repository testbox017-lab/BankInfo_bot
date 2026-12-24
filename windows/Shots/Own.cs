using System.Windows;
using System.Windows.Controls;
using BotApp.Core;
using BotApp.Tests;
using BotApp.Win;
using static BotApp.Shots.Harness;

namespace BotApp.Shots;

/// <summary>Выдуманные данные «Курсов банков» и проверки их экранов.</summary>
internal static class Own
{
    private static readonly double Now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();

    public static readonly List<BotEvent> Notes =
    [
        new(1, Now - 90000, false, "☀️ Курсы на сегодня", "ПриватБанк, наличные: USD 41.40 / 42.00, EUR 47.90 / 48.90", "digest"),
        new(2, Now - 9000, false, "📣 Новый банк в списке", "Добавлен ПУМБ: наличные и карта.", "news"),
        new(3, Now - 60, false, "🎯 USD в ПриватБанке: 42.00", "Продажа наличных дошла до порога 42.00 ₴", "rate", Open: "cash;USD"),
    ];

    public static byte[]? Image(string request) => null;   // графики приложение рисует само

    private static Src S(string bank, string title, string kind) => new($"{bank}_{kind}", $"{title}, {(kind == "cash" ? "наличные" : "карта")}", $"{title}, {(kind == "cash" ? "нал." : "карта")}", bank, kind);
    private static Bank B(string id, string title, params string[] kinds) => new(id, title, [.. kinds.Select(k => S(id, title, k))]);

    private static readonly Catalog Cat = new(
        [new("privat", "ПриватБанк", [new("cash", "ПриватБанк, наличные", "Приват, нал.", "privat", "cash"), new("card", "ПриватБанк, карта", "Приват, карта", "privat", "card")]),
         B("mono", "Монобанк", "card"), new("nbu", "НБУ", [new("nbu", "НБУ, официальный курс", "НБУ", "nbu", "official")]), B("pumb", "ПУМБ", "cash", "card"), B("ukrsib", "UKRSIBBANK", "cash", "card"),
         B("market", "Обменники", "cash")],
        [new("USD", "доллар", "🇺🇸"), new("EUR", "евро", "🇪🇺"), new("PLN", "злотый", "🇵🇱"), new("GBP", "фунт", "🇬🇧")], [7, 30, 90, 365]);

    private static readonly string[] Codes = ["USD", "EUR", "PLN", "GBP", "CHF", "CZK", "JPY", "CAD"];
    private static readonly decimal[] Base = [41.4m, 47.9m, 11.1m, 55.2m, 51.3m, 1.95m, 0.2712m, 29.9m];

    private static List<Rate> Rates(bool single) => Codes.Select((c, i) => new Rate(c, new[] { "доллар США", "евро", "польский злотый", "британский фунт", "швейцарский франк", "чешская крона", "японская иена", "канадский доллар" }[i], "🇺🇸",
        Buy: Base[i], Sale: single ? Base[i] : Math.Round(Base[i] * 1.015m, 4), Change: i == 2 ? null : i % 2 == 0 ? 0.15m : -0.07m)).ToList();

    private static ChartResp Chart(string request)
    {
        var all = request.Contains("source=all_");
        var end = (long)Now;
        var days = int.Parse(request.Split("days=")[1]);
        var start = end - days * 86400L;
        Line Make(string label, double from, int seed)
        {
            var points = new List<double[]>();
            var v = from;
            for (var i = 0; i < 40; i++)
            {
                v += Math.Sin(i * 0.7 + seed) * 0.06 + 0.012;
                points.Add([start + i * (end - start) / 40.0, Math.Round(v, 2)]);
            }
            return new(label, points);
        }
        return new(all ? "all_cash" : "cash", "USD", days, start, end, all ? null : "2026-12-01",
            all ? [Make("ПриватБанк", 41.6, 0), Make("ПУМБ", 41.75, 2), Make("UKRSIBBANK", 41.5, 4), Make("Обменники", 41.9, 1)] : [Make("Покупка", 41, 0), Make("Продажа", 41.6, 0)]);
    }

    private static readonly BankSettings Settings = new(
        new Daily("08:00", false, ["cash", "nbu"], ["USD", "EUR"], [new("cash", "ПриватБанк, наличные"), new("card", "ПриватБанк, карта"), new("nbu", "НБУ"), new("metals", "Металлы"), new("crypto", "Криптовалюты")], [.. Codes]),
        [23, 8],
        [new(1, "1", "ПриватБанк, наличные: USD ≥ 42.10 (продажа)", true, false, "cash", "USD", "sale", 42.1m), new(2, "2", "НБУ: EUR ±1%", Kind: "nbu", Ccy: "EUR", Side: "sale"),
         new(3, "3", "⭐ Наличные: USD ≤ 41.20 (купить)", true, true, "best_cash", "USD", "sale", 41.2m)],
        [new("metal", "Металлы", "₴/г", [new("XAU", "Золото"), new("XAG", "Серебро")]), new("crypto", "Криптовалюты", "$", [new("BTC", "Bitcoin"), new("ETH", "Ethereum")])],
        [new("best_cash", "Наличные"), new("best_card", "Карта")], ["USD", "EUR", "PLN", "GBP"]);

    private static string At => DateTimeOffset.UtcNow.AddMinutes(-7).ToString("o");

    public static object? Answer(string request, string path) => path switch
    {
        "/sources" => Cat,
        "/rates" when request.Contains("source=nbu") => new RatesResp(Cat.Sources.First(s => s.Id == "nbu"), At, false, Rates(true), new(DateTime.Today.AddDays(1).ToString("yyyy-MM-dd"), Rates(true))),
        "/rates" => new RatesResp(Cat.Sources.First(s => request.EndsWith("source=" + s.Id)), At, request.Contains("mono"), Rates(false)),
        "/compare" => new CompareResp("USD", 41.52m,
            [new(Cat.Sources.First(), "ПриватБанк", 41.4m, 42m, At), new(S("pumb", "ПУМБ", "cash"), "ПУМБ", 41.45m, 41.95m, At), new(S("ukrsib", "UKRSIBBANK", "cash"), "UKRSIBBANK", 41.3m, 42.1m, "2026-12-23T15:00:00Z", true),
             new(S("market", "Обменники", "cash"), "Обменники", null, null)],
            new(["pumb_cash"], 41.95m, ["pumb_cash"], 41.45m)),
        "/metals" => new MetalsResp(At, false, [new("XAU", "золото", 181234.5m, 5826.91m, "2026-12-24"), new("XAG", "серебро", 2712.3m, 87.2m, "2026-12-24")]),
        "/crypto" => new CryptoResp(At, false, [new("BTC", "Bitcoin", 98765.4m, 4089000m, 1.24m), new("ETH", "Ethereum", 3456.7m, 143000m, -2.1m), new("PEPE", "Pepe", 0.00001234m, 0.000511m, 0)]),
        "/chart" => Chart(request),
        "/alerts/value" => new ValueResp(request.Contains("kind=metal") ? 5826.91m : 42m),
        "/settings" or "/alerts" or "/alerts/delete" => Settings,
        _ => null,
    };

    public static void Light(Shell shell, FakeBot bot, MainWindow w)
    {
        void Body(string expected, string what) { if (!bot.LastBody.Contains(expected)) Failed.Add($"{what}: {bot.LastBody}"); }

        w.Go("rates");
        Wait(w);
        bool Seen(string code) => All<TextBlock>(w).Any(t => TextOf(t) == code && t.IsVisible);
        if (!Seen("CHF")) Failed.Add("Без своих валют видны не все");
        Modal(w, "⭐ Мои валюты", d => { Click(d, "JPY"); Shot(d, "mine", wait: false); Click(d, "Сохранить"); });
        Wait(w);
        if (Seen("CHF") || !Seen("JPY")) Failed.Add("Мои валюты не применились");
        Click(w, "Ещё валюты: 7");
        ShotTall(w, "rates-mine");
        if (!Seen("CHF")) Failed.Add("Остальные валюты не раскрылись");
        shell.Settings.Choose("my_ccys", "");
        Click(w, "Монобанк");
        Shot(w, "rates-stale");
        Click(w, "НБУ");
        ShotTall(w, "rates-nbu");
        Click(w, "🥇 Металлы");
        Shot(w, "metals");
        Click(w, "₿ Крипто");
        Shot(w, "crypto");
        Click(w, "ПриватБанк");
        Wait(w);
        Modal(w, "🎯 Добавить сигнал",
            [d => { Find<TextBox>(d)!.Text = "42"; if (!Shows(d, "Сейчас: 42.00")) Failed.Add("Нет текущего курса в новом сигнале"); Find<TextBox>(d)!.Text = "42,5"; Shot(d, "alert-new", wait: false); Click(d, "Дальше"); }, .. Yes("alert-ask")]);
        Sent(bot, "POST /alerts");
        Body("""{"kind":"cash","ccy":"USD","side":"sale","threshold":"42.5"}""", "Новый сигнал");

        w.Go("compare");
        Wait(w);
        Click(w, "₴");
        Shot(w, "compare-uah");
        Find<TextBox>(w)!.Text = "abc";
        Shot(w, "compare-bad");

        w.Go("charts");
        Wait(w);
        Find<Plot>(w)!.Point(0.6);
        ShotTall(w, "charts-point");
        Click(w, "Приват, нал.");
        Click(w, "Год");
        ShotTall(w, "charts-bank");

        w.Go("alerts");
        Wait(w);
        Modal(w, "➕ Добавить сигнал",
            [d => Click(d, "🥇 Металлы"), d => Click(d, "Изменится на %"), d => { Click(d, "2%"); Shot(d, "alert-metal", wait: false); Click(d, "Дальше"); }, .. Yes()]);
        Body("""{"kind":"metal","ccy":"XAU","side":"sale","threshold":"2%"}""", "Сигнал о металле");
        Modal(w, "➕ Добавить сигнал",
            [d => Click(d, "⭐ Лучший курс"), d => { Find<TextBox>(d)!.Text = "41"; Shot(d, "alert-best", wait: false); Click(d, "Дальше"); }, .. Yes()]);
        Body("""{"kind":"best_cash","ccy":"USD","side":"sale","threshold":"41"}""", "Сигнал о лучшем курсе");
        Modal(w, "Удалить: НБУ: EUR ±1%", d => { Shot(d, "alert-delete", wait: false); Click(d, "Да"); });
        Sent(bot, "POST /alerts/delete");
        Body("\"id\":2", "Удаление сигнала");

        w.Go("digest");
        Wait(w);
        Click(w, "PLN");
        Modal(w, "Сохранить", Yes());
        Body("""{"digest_ccys":["USD","EUR","PLN"]}""", "Сводка");

        shell.OpenNote(shell.Notes.All.First(n => n.Open != ""));
        Shot(w, "note-rate");
        if (w.Section != "rates") Failed.Add("Сигнал открыл раздел " + w.Section);
        w.CloseBanner();
    }

    public static void Dark(Shell shell, FakeBot bot, MainWindow w) { }
    public static void ReadOnly(Shell shell, FakeBot bot, MainWindow w) { }
}
