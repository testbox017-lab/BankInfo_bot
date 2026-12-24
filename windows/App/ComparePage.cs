using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Выгода: одна валюта во всех банках, где выгоднее и пересчёт суммы прямо в таблице.</summary>
public class ComparePage : CatalogPage
{
    private ContentControl _table = new() { Focusable = false };
    private readonly TextBox _amount;
    private string _ccy, _kind;
    private bool _inUah;
    private CompareResp? _data;

    public ComparePage(Shell shell, BotApi api, string open) : base(shell, api)
    {
        var o = open.Split(';');
        _ccy = o.Length > 1 ? o[1] : shell.Settings.Choice("compare_ccy", "USD");
        _kind = o[0].StartsWith("best_") ? o[0][5..] : shell.Settings.Choice("compare_kind", "cash");
        _amount = Ui.Input("100", 16, 140);
        System.Windows.Automation.AutomationProperties.SetName(_amount, "Сумма");
        _amount.TextChanged += (_, _) => Show();
    }

    protected override UIElement Build(Catalog cat)
    {
        if (cat.Compare!.All(c => c.Code != _ccy)) _ccy = cat.Compare![0].Code;
        if (_amount.Parent is Panel p) p.Children.Remove(_amount);
        var unit = new ContentControl { Focusable = false };
        void Units() => unit.Content = Ui.Chips([(false, _ccy), (true, "₴")], _inUah, v => { _inUah = v; Show(); });
        Units();
        Load();
        var label = Ui.Text("Сумма");
        label.VerticalAlignment = VerticalAlignment.Center;
        var sum = Ui.Row(8, label, _amount, unit);
        unit.Margin = new Thickness(8, 2, 0, 0);
        sum.Margin = new Thickness(0, 0, 0, 10);
        return Ui.Column(0,
            Ui.Chips(cat.Compare!.Select(c => (c.Code, Flags.Text(c.Flag) + c.Code)), _ccy, c => { Shell.Settings.Choose("compare_ccy", _ccy = c); Units(); Load(); }),
            Ui.Chips([("cash", "Наличные"), ("card", "Карта")], _kind, k => { Shell.Settings.Choose("compare_kind", _kind = k); Load(); }),
            sum);
    }

    private void Load()
    {
        var (ccy, kind) = (_ccy, _kind);
        _data = null;
        Body.Content = new Loader<CompareResp>(Api, (a, ct) => a.Compare(ccy, kind, ct), d =>
        {
            _data = d;
            _table = new ContentControl { Focusable = false };
            Show();
            return _table;
        });
    }

    private void Show()
    {
        if (_data is { } d) _table.Content = Render(d, Num.Amount(_amount.Text));
    }

    private UIElement Render(CompareResp d, decimal? amount)
    {
        // сумма с её валютой: результат в гривнах, если считаем от валюты, и наоборот
        string Sum(decimal v) => Num.Money(v) + (_inUah ? " " + d.Code : " ₴");
        string Banks(List<string>? ids) => string.Join(", ", (d.Rows ?? []).Where(r => (ids ?? []).Contains(r.Source?.Id ?? "")).Select(r => r.BankTitle));
        UIElement Line(string title, List<string>? banks, decimal rate, string? sum) =>
            Ui.Column(2, Ui.Text(title, 13), Ui.Text($"{Banks(banks)} по {Num.Rate(rate)} ₴", 16, bold: true), sum == null ? null : Ui.Text(sum));

        UIElement best;
        if (d.Best is not { } b) best = Ui.Text("Сейчас ни один банк не вернул свежий курс этой валюты.");
        else
        {
            var c = amount is { } a ? Num.Convert(a, b.SellRate, b.BuyRate, _inUah) : null;
            best = Ui.Column(12,
                Line($"🛒 Купить {d.Code} дешевле всего", b.BuyFrom, b.BuyRate, c is { } x ? (_inUah ? "получите " : "заплатите ") + Sum(x.Buy) : null),
                Line($"💰 Продать {d.Code} дороже всего", b.SellTo, b.SellRate, c is { } y ? (_inUah ? "отдадите " : "получите ") + Sum(y.Sell) : null));
        }

        UIElement Cell(decimal? rate, string? sum, bool top) => rate is not { } r ? Ui.Text("—") : Number((top ? "✅ " : "") + Num.Rate(r), sum, bold: top);
        var rows = (d.Rows ?? []).Select(r =>
        {
            var c = amount is { } a && r.Buy is { } buy && r.Sale is { } sale ? Num.Convert(a, buy, sale, _inUah) : null;
            var id = r.Source?.Id ?? "";
            return (new UIElement?[]
            {
                Ui.Column(0, Ui.Text(r.BankTitle, 15), r.Stale ? Ui.Text($"⚠️ на {Num.Time(r.UpdatedAt)}", 12) : null),
                Cell(r.Buy, c is { } x ? Sum(x.Sell) : null, d.Best?.SellTo?.Contains(id) == true),
                Cell(r.Sale, c is { } y ? Sum(y.Buy) : null, d.Best?.BuyFrom?.Contains(id) == true),
            }, (Action?)null);
        });
        return Ui.Narrow(Ui.Column(12,
            Ui.Card(Ui.Column(10, Ui.Title("Где выгоднее"), best, d.Nbu is { } nbu ? Ui.Small($"🏛 НБУ: {Num.Rate(nbu)} ₴") : null)),
            Ui.Card(Ui.Table([1.1, 1, 1], rows.Prepend((new UIElement?[] { Ui.Small("Банк"), Ui.Small("Покупка"), Ui.Small("Продажа") }, null)))),
            amount == null ? _amount.Text.Trim() == "" ? null : Ui.Error("Сумма — число больше нуля.")
                : Ui.Small(_inUah ? "Под курсом: сколько валюты нужно сдать (покупка) или получится купить (продажа) на эту сумму."
                    : "Под курсом: сколько за эту сумму вы получите (покупка) или заплатите (продажа)."),
            Ui.Small("✅ — лучший курс. Средний курс обменников дан для справки.")));
    }
}
