using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Разделы «Курсов банков». MainWindow сам добавляет «Сообщения» и «Настройки».</summary>
public static class Screens
{
    public static readonly Section[] Sections =
    [
        new("rates", "🏦 Курсы", Live: true),
        new("compare", "⚖️ Выгода", Live: true),
        new("charts", "📈 Графики"),
        new("alerts", "🎯 Сигналы"),
        new("digest", "☀️ Сводка и тишина"),
    ];

    /// <param name="arg">«источник;валюта» из сообщения бота.</param>
    public static UIElement Open(string section, Shell shell, BotApi api, string arg) => section switch
    {
        "compare" => new ComparePage(shell, api, arg),
        "charts" => new ChartsPage(shell, api),
        "alerts" => new AlertsPage(shell, api),
        "digest" => new DigestPage(api),
        _ => new RatesPage(shell, api, arg),
    };

    /// <summary>Куда ведёт сообщение бота: сигнал — к своему курсу, остальное — в историю.</summary>
    public static (string Section, string Arg) For(Note n) =>
        n.Open == "" ? ("notes", "") : (n.Open.StartsWith("best_") ? "compare" : "rates", n.Open);

    /// <summary>Для значка в трее: того, что «идёт прямо сейчас», у курсов нет.</summary>
    public static Task<string?> Alarm(BotApi api) => Task.FromResult<string?>(null);
}

/// <summary>Экран, которому нужен справочник банков: сначала сохранённый на ПК, потом свежий.</summary>
public abstract class CatalogPage : UserControl, IPage
{
    protected readonly Shell Shell;
    protected readonly BotApi Api;
    private bool _busy;

    /// <summary>Загружаемая часть экрана, под кнопками выбора.</summary>
    protected ContentControl Body { get; } = new() { Focusable = false };
    protected Catalog? Cat { get; private set; }

    protected CatalogPage(Shell shell, BotApi api)
    {
        (Shell, Api) = (shell, api);
        Focusable = false;
        Loaded += (_, _) => { if (Cat == null) Start(); };
    }

    /// <summary>Верх экрана — кнопки выбора; содержимое — в Body.</summary>
    protected abstract UIElement Build(Catalog cat);

    private async void Start()
    {
        if (_busy) return;
        _busy = true;
        try { Use(await Api.Saved().Catalog()); }
        catch (Exception e) when (e is NotSaved or ApiError) { Content = Ui.Small("Загрузка…"); }
        try { Use(await Api.Catalog()); }
        catch (ApiError e) { if (Cat == null) Content = Ui.Error(e.Message); }
        finally { _busy = false; }
    }

    private void Use(Catalog c)
    {
        if (c.Banks is not { Count: > 0 } || c.Compare is not { Count: > 0 } || c.Periods is not { Count: > 0 }) return;
        if (Cat != null && Json.Write(c).AsSpan().SequenceEqual(Json.Write(Cat))) return;
        Cat = c;
        Rebuild();
    }

    protected void Rebuild()
    {
        if (Body.Parent is Panel p) p.Children.Remove(Body);
        var top = Build(Cat!);
        var d = new DockPanel();
        DockPanel.SetDock(top, Dock.Top);
        d.Children.Add(top);
        d.Children.Add(Body);
        Content = d;
    }

    public void Reload()
    {
        if (Cat == null) Start();
        else MainWindow.FindPage(Body)?.Reload();
    }

    /// <summary>«Данные на 14:30» — время курса в самом банке, а не загрузки.</summary>
    protected static TextBlock? DataTime(string? at, bool stale) => Num.Time(at) is not { } t ? null
        : stale ? Ui.Text($"⚠️ Источник не отвечает, данные на {t}", 13) : Ui.Small($"Данные на {t} (Киев)");

    /// <summary>Число справа и мелкая строка под ним.</summary>
    protected static UIElement Number(string value, string? under = null, bool bold = false)
    {
        var top = Ui.Text(value, 15, bold: bold, wrap: false);
        top.HorizontalAlignment = HorizontalAlignment.Right;
        if (string.IsNullOrEmpty(under)) return top;
        var sub = Ui.Small(under);
        (sub.HorizontalAlignment, sub.TextAlignment) = (HorizontalAlignment.Right, TextAlignment.Right);
        return Ui.Column(0, top, sub);
    }
}
