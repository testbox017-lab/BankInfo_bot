using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Графики: продажа во всех банках сразу или один банк (покупка и продажа).</summary>
public class ChartsPage(Shell shell, BotApi api) : CatalogPage(shell, api)
{
    private readonly ContentControl _codes = new() { Focusable = false };
    private string _source = shell.Settings.Choice("chart_source", Rules.AllCash);
    private string _ccy = shell.Settings.Choice("chart_ccy", "USD");
    private int _days = int.TryParse(shell.Settings.Choice("chart_days"), out var d) ? d : 30;

    protected override UIElement Build(Catalog cat)
    {
        if (_source is not (Rules.AllCash or Rules.AllCard) && cat.Sources.All(s => s.Id != _source)) _source = Rules.AllCash;
        if (!cat.Periods!.Contains(_days)) _days = cat.Periods[0];
        if (_codes.Parent is Panel p) p.Children.Remove(_codes);
        Codes();
        return Ui.Column(0,
            Ui.Chips(cat.Sources.Select(s => (s.Id, s.Short)).Prepend((Rules.AllCard, "Все, карта")).Prepend((Rules.AllCash, "Все, наличные")), _source,
                s => { Set("chart_source", _source = s); Codes(); }),
            _codes,
            Ui.Chips(ChartCard.Periods(cat), _days, d => { Set("chart_days", (_days = d).ToString()); Load(); }));
    }

    private void Set(string key, string value) => Shell.Settings.Choose(key, value);

    /// <summary>У банка свой список валют: берём его из курсов; для всех банков — общий список сравнения.</summary>
    private async void Codes()
    {
        var source = _source;
        var common = Cat!.Compare!.Select(c => c.Code).ToList();
        void Show(List<string> codes)
        {
            if (!codes.Contains(_ccy)) _ccy = codes[0];
            _codes.Content = Ui.Chips(codes.Select(c => (c, c)), _ccy, c => { Set("chart_ccy", _ccy = c); Load(); });
            Load();
        }
        if (source is Rules.AllCash or Rules.AllCard) { Show(common); return; }
        try
        {
            var own = ((await Api.Rates(source)).Rates ?? []).Where(r => r.Base == "UAH").Select(r => r.Code).ToList();
            if (source == _source) Show(own.Count > 0 ? own : common);
        }
        catch (ApiError) { if (source == _source) Show(common); }
    }

    private void Load()
    {
        var all = _source is Rules.AllCash or Rules.AllCard;
        // цвет закреплён за банком: он не меняется, если у другого банка в этот раз нет истории
        List<string> slots = !all ? [] : Cat!.Sources.Where(s => s.Kind == (_source == Rules.AllCash ? "cash" : "card"))
            .Select(s => Cat.Banks!.First(b => b.Id == s.Bank).Title).ToList();
        var title = all ? $"Продажа {_ccy} во всех банках, ₴" : $"{Cat!.Sources.First(s => s.Id == _source).Title}, {_ccy}, ₴";
        Body.Content = ChartCard.Loader(Api, _source, _ccy, _days, title, slots);
    }
}

/// <summary>График и пороги моих уведомлений на нём.</summary>
public record ChartData(ChartResp Chart, List<decimal> Marks);

/// <summary>Карточка графика: линии, под ними курс каждого банка — последний или под указателем мыши.</summary>
public static class ChartCard
{
    public static IEnumerable<(int, string)> Periods(Catalog cat) => cat.Periods!.Select(p => (p, p == 365 ? "Год" : p + " д"));

    public static Loader<ChartData> Loader(BotApi api, string source, string ccy, int days, string title, List<string> slots)
    {
        var hidden = new HashSet<string>();
        return new Loader<ChartData>(api, async (a, ct) =>
        {
            var chart = await a.Chart(source, ccy, days, ct);
            List<decimal> marks = [];
            try { marks = Rules.Marks((await a.Settings(ct)).Alerts, source, ccy); }
            catch (Exception e) when (e is NotSaved or ApiError) { }   // без порогов график всё равно полезен
            return new(chart, marks);
        }, d => Ui.Narrow(Card(d, title, slots, hidden), 1100));
    }

    private static UIElement? Since(ChartResp d) => d.Since == null ? null : Ui.Small($"Бот записывает этот курс с {Num.Date(d.Since)}.");

    private static Border Card(ChartData data, string title, List<string> slots, HashSet<string> hidden)
    {
        var d = data.Chart;
        var lines = (d.Series ?? []).Where(l => l.Points is { Count: > 0 }).ToList();
        if (lines.Count == 0) return Ui.Card(Ui.Column(8, Ui.Title(title), Ui.Text("Истории пока мало для графика."), Since(d)));
        int Color(int i) => slots.IndexOf(lines[i].Label) is >= 0 and var n ? n : i;

        var time = Ui.Text("", 13, bold: true);
        var range = Ui.Small("");
        var marks = new ContentControl { Focusable = false };
        var values = lines.Select(_ => Ui.Text("", 15)).ToList();
        var plot = new Plot { Height = 260 };

        void At(double? t)
        {
            Ui.Set(time, t is { } x ? Num.Time(DateTimeOffset.FromUnixTimeSeconds((long)x), DateTimeOffset.Now) : "Последний курс");
            for (var i = 0; i < lines.Count; i++)
                Ui.Set(values[i], (t is { } y ? Rules.At(lines[i], y) : lines[i].Points![^1][1]) is { } v ? Num.Rate((decimal)v) : "—");
        }

        void Draw()
        {
            var shown = Enumerable.Range(0, lines.Count).Where(i => !hidden.Contains(lines[i].Label)).ToList();
            if (shown.Count == 0) shown = Enumerable.Range(0, lines.Count).ToList();
            var all = shown.SelectMany(i => lines[i].Points!).Select(p => p[1]).ToList();
            var (low, high) = Rules.PlotRange(all.Min(), all.Max(), data.Marks.Select(m => (double)m));
            var levels = data.Marks.Select(m => (double)m).Where(m => m >= low && m <= high).ToList();
            plot.Show(d, shown.Select(i => (lines[i], Color(i))).ToList(), low, high, levels);
            Ui.Set(range, $"Мин. {Num.Rate((decimal)all.Min())} · макс. {Num.Rate((decimal)all.Max())}");
            marks.Content = data.Marks.Count == 0 ? null : Ui.Column(0, [.. data.Marks.Select(m =>
                Ui.Small($"🎯 Порог вашего сигнала: {Num.Rate(m)}" + (levels.Contains((double)m) ? "" : ", за пределами графика")))]);
        }

        plot.Pointed += At;
        At(null);
        Draw();
        System.Windows.Automation.AutomationProperties.SetName(plot, $"График: {title}");

        var legend = new StackPanel();
        for (var i = 0; i < lines.Count; i++)
        {
            var label = lines[i].Label;
            var row = new DockPanel { Background = Brushes.Transparent, Margin = new Thickness(0, 3, 0, 3) };
            var mark = new Swatch { Slot = Color(i), Width = 16, Height = 4, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            var name = Ui.Text(label);
            DockPanel.SetDock(mark, Dock.Left);
            DockPanel.SetDock(values[i], Dock.Right);
            row.Children.Add(mark);
            row.Children.Add(values[i]);
            row.Children.Add(name);
            if (lines.Count > 1)
            {
                void Paint() => (row.Opacity, name.TextDecorations) = hidden.Contains(label) ? (0.45, TextDecorations.Strikethrough) : (1, null);
                Paint();
                row.Cursor = Cursors.Hand;
                row.MouseLeftButtonUp += (_, _) => { if (!hidden.Remove(label)) hidden.Add(label); Paint(); Draw(); };
            }
            legend.Children.Add(row);
        }
        return Ui.Card(Ui.Column(8, Ui.Title(title), time, plot, legend, marks, range,
            Ui.Small("Наведите мышь на график, чтобы увидеть курс на тот момент." + (lines.Count > 1 ? " Нажмите на название, чтобы скрыть линию." : "")), Since(d)));
    }
}

/// <summary>Цвета линий. Восемь различимы и при дальтонизме; порядок не менять. Те же, что на телефоне.</summary>
public abstract class Painted : FrameworkElement
{
    private static readonly uint[] Light = [0x257DE0, 0xF47230, 0x00B894, 0xF2A600, 0xEE7FAC, 0x008A17, 0x6A4CE2, 0xEC4647];
    private static readonly uint[] Dark = [0x338CED, 0xE76624, 0x00A888, 0xD28E05, 0xE24D8B, 0x0AAC23, 0x9887EF, 0xEB6263];

    /// <summary>Цвет текста темы: сменилась тема — элемент перерисуется.</summary>
    public static readonly DependencyProperty InkProperty = Theme(nameof(Ink));

    protected static DependencyProperty Theme(string name) =>
        DependencyProperty.Register(name, typeof(Brush), typeof(Painted), new FrameworkPropertyMetadata(Brushes.Black, FrameworkPropertyMetadataOptions.AffectsRender));

    protected Painted() => SetResourceReference(InkProperty, "TextFillColorPrimaryBrush");

    public Brush Ink => (Brush)GetValue(InkProperty);

    protected Brush Color(int slot)
    {
        var dark = Ink is SolidColorBrush { Color: { R: > 128 } };   // светлый текст — тёмная тема
        var c = (dark ? Dark : Light)[slot % Light.Length];
        var b = new SolidColorBrush(System.Windows.Media.Color.FromRgb((byte)(c >> 16), (byte)(c >> 8), (byte)c));
        b.Freeze();
        return b;
    }
}

public class Swatch : Painted
{
    public int Slot { get; init; }
    protected override void OnRender(DrawingContext dc) => dc.DrawRoundedRectangle(Color(Slot), null, new Rect(RenderSize), 2, 2);
}

/// <summary>Сам график: линии ступенями (курс держится, пока банк его не сменит), пороги пунктиром, отметка под мышью.</summary>
public class Plot : Painted
{
    private const double Top = 6, Bottom = 22, Gap = 8;
    public static readonly DependencyProperty MutedProperty = Theme(nameof(Muted));
    public static readonly DependencyProperty NetProperty = Theme(nameof(Net));
    public static readonly DependencyProperty SurfaceProperty = Theme(nameof(Surface));

    private ChartResp _d = new();
    private List<(Line Line, int Color)> _lines = [];
    private List<double> _levels = [];
    private double _low, _high, _axis;
    private double? _at;

    /// <summary>Время под мышью; null — мышь ушла.</summary>
    public event Action<double?>? Pointed;

    private Brush Muted => (Brush)GetValue(MutedProperty);
    private Brush Net => (Brush)GetValue(NetProperty);
    private Brush Surface => (Brush)GetValue(SurfaceProperty);

    public Plot()
    {
        SetResourceReference(MutedProperty, "TextFillColorSecondaryBrush");
        SetResourceReference(NetProperty, "DividerStrokeColorDefaultBrush");
        SetResourceReference(SurfaceProperty, "SolidBackgroundFillColorBaseBrush");
        ClipToBounds = true;
    }

    public void Show(ChartResp d, List<(Line, int)> lines, double low, double high, List<double> levels)
    {
        (_d, _lines, _low, _high, _levels) = (d, lines, low, high, levels);
        InvalidateVisual();
    }

    private double Span => Math.Max(1, _d.End - _d.Start);

    /// <summary>Поставить отметку времени (доля ширины графика 0…1) или убрать её.</summary>
    public void Point(double? share)
    {
        _at = share is { } s ? _d.Start + Math.Clamp(s, 0, 1) * Span : null;
        InvalidateVisual();
        Pointed?.Invoke(_at);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        var x = e.GetPosition(this).X - _axis;
        Point(x < 0 ? null : x / Math.Max(1, ActualWidth - _axis));   // над подписями оси отметки нет
    }
    protected override void OnMouseLeave(MouseEventArgs e) => Point(null);

    protected override void OnRender(DrawingContext dc)
    {
        dc.DrawRectangle(Brushes.Transparent, null, new Rect(RenderSize));   // ловить мышь и между линиями
        if (_lines.Count == 0 || ActualWidth < 80) return;
        var dpi = VisualTreeHelper.GetDpi(this).PixelsPerDip;
        FormattedText Label(string s) => new(s, CultureInfo.InvariantCulture, FlowDirection.LeftToRight, new Typeface(SystemFonts.MessageFontFamily.Source), 11, Muted, dpi);

        // у ровной линии всё равно нужен запас сверху и снизу
        var pad = Math.Max((_high - _low) * 0.08, _high * 0.0005);
        var (lo, hi) = (_low - pad, _high + pad);
        var ticks = Rules.Ticks(lo, hi);
        var labels = ticks.Select(t => Label(Num.Money((decimal)t, _high < 1 ? 4 : 2))).ToList();
        _axis = labels.Max(l => l.Width) + Gap;
        var bottom = ActualHeight - Bottom;
        double X(double t) => _axis + (ActualWidth - _axis) * Math.Clamp((t - _d.Start) / Span, 0, 1);
        double Y(double v) => bottom - (bottom - Top) * ((v - lo) / (hi - lo));

        var grid = new Pen(Net, 1);
        for (var i = 0; i < ticks.Count; i++)
        {
            dc.DrawLine(grid, new Point(_axis, Y(ticks[i])), new Point(ActualWidth, Y(ticks[i])));
            dc.DrawText(labels[i], new Point(_axis - Gap - labels[i].Width, Y(ticks[i]) - labels[i].Height / 2));
        }
        for (var i = 0; i <= 3; i++)
        {
            var t = _d.Start + Span * i / 3;
            var l = Label(Num.InKyiv(DateTimeOffset.FromUnixTimeSeconds((long)t)).ToString(_d.Days > 180 ? "MM.yy" : "dd.MM", CultureInfo.InvariantCulture));
            dc.DrawText(l, new Point(Math.Clamp(X(t) - l.Width / 2, _axis, ActualWidth - l.Width), bottom + 6));
        }
        foreach (var (line, color) in _lines)
        {
            var p = line.Points!;
            var g = new StreamGeometry();
            using (var c = g.Open())
            {
                c.BeginFigure(new Point(X(p[0][0]), Y(p[0][1])), false, false);
                for (var i = 1; i < p.Count; i++)
                {
                    c.LineTo(new Point(X(p[i][0]), Y(p[i - 1][1])), true, true);
                    c.LineTo(new Point(X(p[i][0]), Y(p[i][1])), true, true);
                }
                c.LineTo(new Point(X(_d.End), Y(p[^1][1])), true, true);   // последний курс действует и сейчас
            }
            g.Freeze();
            dc.DrawGeometry(null, new Pen(Color(color), 2) { LineJoin = PenLineJoin.Round }, g);
        }
        var dash = new Pen(Ink, 1.5) { DashStyle = new DashStyle([4, 3], 0) };
        foreach (var m in _levels) dc.DrawLine(dash, new Point(_axis, Y(m)), new Point(ActualWidth, Y(m)));
        if (_at is not { } at) return;
        dc.DrawLine(new Pen(Muted, 1), new Point(X(at), Top), new Point(X(at), bottom));
        foreach (var (line, color) in _lines)
            if (Rules.At(line, at) is { } v)
                dc.DrawEllipse(Color(color), new Pen(Surface, 2), new Point(X(at), Y(v)), 5, 5);   // ободок: точки не сливаются
    }
}
