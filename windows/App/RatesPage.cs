using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Курсы: сверху банк и вид курса, слева валюты, справа график выбранной валюты. Металлы и криптовалюты — списком.</summary>
public class RatesPage : CatalogPage
{
    private const string Metals = "metals", Crypto = "crypto", Mine = "my_ccys";
    private static readonly string[] Main = ["USD", "EUR", "PLN", "GBP"];

    private readonly ContentControl _side = new() { Focusable = false };
    private string _source;
    private string _ccy;
    private int _days = 30;
    private bool _all;   // остальные валюты раскрыты

    public RatesPage(Shell shell, BotApi api, string open) : base(shell, api)
    {
        var o = open.Split(';');
        _source = o[0] switch { "" => shell.Settings.Choice("rates"), "metal" => Metals, var s => s };
        _ccy = o.Length > 1 ? o[1] : "USD";
    }

    protected override UIElement Build(Catalog cat)
    {
        if (_source is not (Metals or Crypto) && cat.Sources.All(s => s.Id != _source)) _source = cat.Sources.First().Id;
        var bank = cat.Banks!.FirstOrDefault(b => (b.Sources ?? []).Any(s => s.Id == _source));
        Load();
        return Ui.Column(0,
            Ui.Chips(cat.Banks!.Select(b => (b.Id, b.Title)).Append((Metals, "🥇 Металлы")).Append((Crypto, "₿ Крипто")), bank?.Id ?? _source, id =>
            {
                // тот же вид курса в другом банке, если он там есть
                var kind = bank?.Sources!.First(s => s.Id == _source).Kind;
                var next = cat.Banks!.FirstOrDefault(b => b.Id == id)?.Sources;
                Pick(next == null ? id : (next.FirstOrDefault(s => s.Kind == kind) ?? next[0]).Id);
            }),
            bank?.Sources is { Count: > 1 } kinds ? Ui.Chips(kinds.Select(s => (s.Id, s.Kind == "cash" ? "Наличные" : "Карта")), _source, Pick) : null);
    }

    private void Pick(string source)
    {
        _source = source;
        Shell.Settings.Choose("rates", source);
        Rebuild();
    }

    private void Load() => Body.Content = _source switch
    {
        Metals => new Loader<MetalsResp>(Api, (a, ct) => a.Metals(ct), MetalList),
        Crypto => new Loader<CryptoResp>(Api, (a, ct) => a.Crypto(ct), CoinList),
        var s => new Loader<RatesResp>(Api, (a, ct) => a.Rates(s, ct), List),
    };

    // ---------- валюты банка ----------

    private UIElement List(RatesResp r)
    {
        if (r.Rates is not { Count: > 0 } all) return Ui.Text("Банк сейчас не показывает курсов.");
        if (all.All(x => x.Code != _ccy)) _ccy = (all.FirstOrDefault(x => x.Code == "USD") ?? all[0]).Code;
        var mine = Shell.Settings.Choice(Mine).Split(',', StringSplitOptions.RemoveEmptyEntries);
        var (top, rest) = Rules.SplitMine(all, mine);
        var next = r.Next?.Rates ?? [];
        var others = Table(rest, header: false);
        Button? more = null;
        void Fold()
        {
            others.Visibility = _all ? Visibility.Visible : Visibility.Collapsed;
            if (more != null) Ui.Set((TextBlock)more.Content, _all ? "▲ Свернуть" : $"▼ Ещё валюты: {rest.Count}");
        }
        if (rest.Count > 0) more = Ui.Button($"Ещё валюты: {rest.Count}", () => { _all = !_all; Fold(); });
        Fold();
        var main = next.Where(x => Main.Contains(x.Code)).ToList();
        var left = Ui.Column(12,
            // курс на завтра важнее остального: он виден сразу, пока его не заменит обычный
            next.Count == 0 ? null : Ui.Card(Ui.Column(4, Ui.Title($"🏛 НБУ на {Num.Date(r.Next!.Date)}"), Table(main.Count > 0 ? main : next.Take(Main.Length).ToList(), header: false)),
                "SystemFillColorAttentionBackgroundBrush"),
            Ui.Card(Ui.Column(8, Ui.Title(r.Source?.Title ?? ""), Table(top, header: true),
                others,
                Ui.Buttons(more, Ui.Button("⭐ Мои валюты", () => ChooseMine(all, mine))))),
            DataTime(r.UpdatedAt, r.Stale),
            Ui.Small("Нажмите на валюту: справа её график."),
            Ui.Small(all.All(x => x.Single) ? "▲▼ — изменение к предыдущему дню."
                : "Покупка: банк покупает валюту у вас. Продажа: банк продаёт её вам. ▲▼ — изменение продажи за сутки."));
        ShowChart();
        var g = new Grid();
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(5, GridUnitType.Star) });
        g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(6, GridUnitType.Star) });
        if (_side.Parent is Panel p) p.Children.Remove(_side);
        _side.Margin = new Thickness(12, 0, 0, 0);
        _side.VerticalAlignment = VerticalAlignment.Top;
        Grid.SetColumn(_side, 1);
        g.Children.Add(left);
        g.Children.Add(_side);
        return g;
    }

    private Grid Table(List<Rate> rates, bool header)
    {
        var single = rates.All(r => r.Single);
        var rows = rates.Select<Rate, (UIElement?[], Action?)>(r =>
        {
            var unit = r.Base == "UAH" ? "" : " " + r.Base;
            var name = Ui.Column(0, Ui.Text($"{Flags.Text(r.Flag)}{r.Code}", 15, bold: true), r.Name == r.Code || r.Name == "" ? null : Ui.Small(r.Name));
            System.Windows.Automation.AutomationProperties.SetName(name, r.Code);
            UIElement?[] cells = single ? [name, Number(Num.Rate(r.Sale) + unit, Num.Change(r.Change))]
                : [name, Number(Num.Rate(r.Buy) + unit), Number(Num.Rate(r.Sale) + unit, Num.Change(r.Change))];
            return (cells, () => { _ccy = r.Code; ShowChart(); });
        });
        UIElement?[] titles = single ? [Ui.Small("Валюта"), Ui.Small("Курс")] : [Ui.Small("Валюта"), Ui.Small("Покупка"), Ui.Small("Продажа")];
        return Ui.Table(single ? [1.3, 1] : [1.3, 1, 1], header ? rows.Prepend((titles, null)) : rows);
    }

    private void ShowChart()
    {
        var (source, ccy) = (_source, _ccy);
        var src = Cat!.Sources.First(s => s.Id == source);
        var chart = new ContentControl { Focusable = false };
        void Load() => chart.Content = ChartCard.Loader(Api, source, ccy, _days, $"{src.Title}, {ccy}, ₴", []);
        Ui.PassWheel(chart);   // колесо над графиком прокручивает страницу
        Load();
        _side.Content = Ui.Column(4, Ui.Chips(ChartCard.Periods(Cat), _days, d => { _days = d; Load(); }), chart,
            Ui.Button("🎯 Добавить сигнал", () => NewAlertDialog.Run(Api, Cat, source, ccy)));
    }

    private void ChooseMine(List<Rate> all, string[] mine)
    {
        var set = mine.ToHashSet();
        var body = Ui.Column(10, Ui.Text("Выбранные валюты будут вверху во всех банках, остальные — под кнопкой. Ничего не выбрано — видны все."),
            Ui.Toggles(all.Select(r => (r.Code, r.Code, set.Contains(r.Code))), (c, on) => on ? set.Add(c) : set.Remove(c)));
        if (!new FormDialog("Мои валюты", body, "Сохранить", () => true).Ask()) return;
        Shell.Settings.Choose(Mine, string.Join(",", set));
        Rebuild();
    }

    // ---------- металлы и криптовалюты ----------

    private UIElement MetalList(MetalsResp r) => r.Metals is not { Count: > 0 } all ? Ui.Text("Курсов сейчас нет.") : Ui.Narrow(Ui.Column(12,
        Ui.Card(Ui.Table([1.4, 1, 1, 0.7], all.Select(m => (new UIElement?[]
        {
            Ui.Column(0, Ui.Text(m.Name.Length == 0 ? m.Code : char.ToUpper(m.Name[0]) + m.Name[1..], 15, bold: true), Ui.Small(m.Code)),
            Number(Num.Money(m.Gram) + " ₴", "за грамм"), Number(Num.Money(m.Ounce) + " ₴", "за унцию"), Signal("metal", m.Code),
        }, (Action?)null)))),
        DataTime(r.UpdatedAt, r.Stale), Ui.Small($"Официальный курс НБУ на {Num.Date(all[0].Date)}.")));

    private UIElement CoinList(CryptoResp r) => r.Coins is not { Count: > 0 } all ? Ui.Text("Курсов сейчас нет.") : Ui.Narrow(Ui.Column(12,
        Ui.Card(Ui.Table([1.4, 1, 1, 0.7], all.Select(c => (new UIElement?[]
        {
            Ui.Column(0, Ui.Text(c.Code, 15, bold: true), Ui.Small(c.Name)),
            Number("$" + Num.Coin(c.Usd), Num.Change(c.Change, "%")), c.Uah is { } uah ? Number(Num.Coin(uah) + " ₴") : null, Signal("crypto", c.Code),
        }, (Action?)null)))),
        DataTime(r.UpdatedAt, r.Stale), Ui.Small("▲▼ — изменение за 24 часа.")));

    private Button Signal(string kind, string code)
    {
        var b = Ui.Button("🎯 Сигнал", () => NewAlertDialog.Run(Api, Cat!, kind, code));
        System.Windows.Automation.AutomationProperties.SetName(b, "Сигнал: " + code);
        return b;
    }
}

public static class Flags
{
    /// <summary>Флагов в шрифтах Windows нет: вместо 🇺🇸 получились бы буквы «US». Остальные значки оставляем.</summary>
    public static string Text(string flag) => flag == "" || flag.EnumerateRunes().Any(r => r.Value is >= 0x1F1E6 and <= 0x1F1FF) ? "" : flag + " ";
}
